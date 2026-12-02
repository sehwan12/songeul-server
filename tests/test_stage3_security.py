"""
Preflight 3단계 보안 조치(PF-012, PF-013) 자동 검증 테스트 스위트.

- PF-012: PyTorch 가중치 SHA-256 무결성 검증(정상 통과·변조/누락 거부),
  weights_only=True·yaml.safe_load·download_enabled=False 강제 확인
- PF-013: DB 예외 시 200 [] 은닉 제거 및 500 표준 JSON 반환,
  401/403/500 보안 이벤트의 JSON 구조화 감사 로그 적재 확인
"""

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-preflight-stage3-security-32bytes!"
os.environ["JWT_ALGORITHM"] = "HS256"
os.environ["JWT_ACCESS_EXPIRE_MINUTES"] = "60"

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from aiModel.utils.model_integrity import (
    verify_easyocr_model_cache,
    verify_model_sha256,
)
from database import get_db
from dependencies.auth import create_jwt_token
from domain import Base
from domain.typeEnum import AuthProvider, UserType
from domain.user import User
from main import create_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Stage3SecurityTestCase(unittest.TestCase):
    """PF-012 및 PF-013 서버 측 조치 완료 기준 통합 검증 테스트."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        cls.SessionTesting = sessionmaker(autocommit=False, autoflush=False, bind=cls.engine)
        Base.metadata.create_all(bind=cls.engine)

    @classmethod
    def tearDownClass(cls) -> None:
        Base.metadata.drop_all(bind=cls.engine)
        cls.engine.dispose()

    def setUp(self) -> None:
        db = self.SessionTesting()
        try:
            Base.metadata.drop_all(bind=self.engine)
            Base.metadata.create_all(bind=self.engine)
            db.add(
                User(
                    user_id=1,
                    firebase_uid="firebase-uid-stage3",
                    provider=AuthProvider.GOOGLE,
                    email="stage3@example.com",
                    nickname="감사테스터",
                    birthdate=datetime(2015, 6, 6),
                    user_type=UserType.CHILD,
                )
            )
            db.commit()
        finally:
            db.close()

    # ------------------------------------------------------------------
    # PF-012: 모델 무결성 검증(SHA-256), weights_only=True, download_enabled=False
    # ------------------------------------------------------------------
    def test_pf012_model_integrity_verification_passes_and_blocks_tampering(self) -> None:
        """실제 캐시 모델은 SHA-256 통과하고, 변조되거나 누락된 파일은 로딩이 거부되어야 합니다."""
        # 1) 저장소 내 실제 EasyOCR 모델 캐시 검증 통과
        verify_easyocr_model_cache(PROJECT_ROOT / ".easyocr_cache")

        # 2) 변조된 파일 -> ValueError 거부
        with tempfile.TemporaryDirectory() as tmpdir:
            tampered_file = Path(tmpdir) / "korean_g2.pth"
            tampered_file.write_bytes(b"malicious-pickle-payload")
            with self.assertRaises(ValueError):
                verify_model_sha256(tampered_file, "0" * 64)

            # 3) 누락된 파일 -> FileNotFoundError 거부
            with self.assertRaises(FileNotFoundError):
                verify_easyocr_model_cache(tmpdir)

    def test_pf012_no_unsafe_deserialization_or_runtime_download(self) -> None:
        """EasyOCR 및 평가 컨트롤러에서 weights_only=False, yaml.FullLoader, download_enabled=True가 없어야 합니다."""
        recognition_src = (PROJECT_ROOT / "aiModel/easyocr_mk2/recognition.py").read_text(encoding="utf-8")
        detection_src = (PROJECT_ROOT / "aiModel/easyocr_mk2/detection.py").read_text(encoding="utf-8")
        dbnet_src = (PROJECT_ROOT / "aiModel/easyocr_mk2/DBNet/DBNet.py").read_text(encoding="utf-8")
        easyocr_src = (PROJECT_ROOT / "aiModel/easyocr_mk2/easyocr.py").read_text(encoding="utf-8")
        eval_src = (PROJECT_ROOT / "controller/evaluation.py").read_text(encoding="utf-8")

        self.assertNotIn("weights_only=False", recognition_src)
        self.assertNotIn("weights_only=False", detection_src)
        self.assertIn("weights_only=True", recognition_src)
        self.assertIn("weights_only=True", detection_src)
        self.assertIn("weights_only=True", dbnet_src)
        self.assertNotIn("FullLoader", easyocr_src)
        self.assertIn("yaml.safe_load", easyocr_src)
        self.assertIn("download_enabled=False", eval_src)
        self.assertNotIn("download_enabled=True", eval_src)

    # ------------------------------------------------------------------
    # PF-013: DB 예외 500 표준 응답 및 401/403/500 구조화 보안 감사 로그
    # ------------------------------------------------------------------
    def test_pf013_db_error_returns_500_instead_of_empty_200_and_logs_structured_audit(self) -> None:
        """DB 장애 시 200 [] 은닉 대신 500 표준 JSON을 반환하고 구조화 감사 로그를 남겨야 합니다."""
        test_app = create_app()

        class _BrokenSession:
            def query(self, *args, **kwargs):
                raise OperationalError("SELECT 1", {}, Exception("db down"))

        def _broken_db():
            yield _BrokenSession()

        test_app.dependency_overrides[get_db] = _broken_db
        client = TestClient(test_app, raise_server_exceptions=False)

        with self.assertLogs("songeul.security.audit", level="ERROR") as captured:
            res = client.get("/api/data/step")

        self.assertEqual(res.status_code, 500)
        self.assertEqual(res.json(), {"detail": "Internal server error"})

        parsed_logs = [json.loads(record.getMessage()) for record in captured.records]
        self.assertTrue(
            any(
                entry["event"] == "unhandled_error"
                and entry["status_code"] == 500
                and entry["path"] == "/api/data/step"
                and entry["error_type"] == "OperationalError"
                for entry in parsed_logs
            )
        )

    def test_pf013_401_and_403_security_events_logged_as_structured_json(self) -> None:
        """401 인증 실패 및 403 IDOR 거부 이벤트가 민감 토큰 없이 JSON 구조화 로그로 기록되어야 합니다."""
        test_app = create_app()

        def _override_db():
            db = self.SessionTesting()
            try:
                yield db
            finally:
                db.close()

        test_app.dependency_overrides[get_db] = _override_db
        client = TestClient(test_app)
        token = create_jwt_token("firebase-uid-stage3")

        with self.assertLogs("songeul.security.audit", level="WARNING") as captured:
            res_401 = client.get("/api/user/getProfile/1")
            res_403 = client.get(
                "/api/user/getProfile/999",
                headers={"Authorization": f"Bearer {token}"},
            )

        self.assertEqual(res_401.status_code, 401)
        self.assertEqual(res_403.status_code, 403)

        raw_messages = [record.getMessage() for record in captured.records]
        parsed_logs = [json.loads(msg) for msg in raw_messages]

        # JWT 원문이 감사 로그에 절대 노출되지 않는지 검증
        for msg in raw_messages:
            self.assertNotIn(token, msg)

        self.assertTrue(
            any(
                entry["event"] == "auth_failure"
                and entry["status_code"] == 401
                and entry["path"] == "/api/user/getProfile/1"
                for entry in parsed_logs
            )
        )
        self.assertTrue(
            any(
                entry["event"] == "forbidden_access"
                and entry["status_code"] == 403
                and entry["path"] == "/api/user/getProfile/999"
                for entry in parsed_logs
            )
        )


if __name__ == "__main__":
    unittest.main()
