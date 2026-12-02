"""
Preflight 2단계 보안 조치(PF-006, PF-007, PF-008, PF-009, PF-011) 자동 검증 테스트 스위트.

- PF-006: JWT 비밀키 32자 미만 기동 거부, 알고리즘 제한, 가입 Firebase 클레임 우선, 로그아웃 Firebase 폐기
- PF-007: 위장 HTML 업로드 415 거부, 5MB 초과 413 거부, 해상도 초과 400 거부, Host 헤더 인젝션 차단, JPEG 재인코딩
- PF-008: 손글씨 평가 결과 단일 DB 트랜잭션 원자성(중간 실패 시 고아 레코드 0건)
- PF-009: 운영 환경 OpenAPI 404 비활성화, CORS 화이트리스트 검증, Nginx 보안 설정 정적 검증
- PF-011: Dockerfile 비루트/Python 3.11/HEALTHCHECK, PostgreSQL 16/로컬 바인딩, CI SHA 고정 및 보안 게이트 검증
"""

from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-preflight-stage2-security-32bytes!"
os.environ["JWT_ALGORITHM"] = "HS256"
os.environ["JWT_ACCESS_EXPIRE_MINUTES"] = "60"

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from config import validate_startup_config
from database import get_db
from dependencies.auth import create_jwt_token
from domain import Base
from domain.missionRecord import MissionRecord
from domain.result import Result
from domain.step import Step
from domain.typeEnum import AuthProvider, UserType, WritingType
from domain.user import User
import controller.auth as auth_controller
from main import app, create_app
from service.missionRecordService import save_evaluation_outcome

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _make_image_bytes(fmt: str = "PNG", size: tuple[int, int] = (800, 600)) -> bytes:
    """지정된 포맷과 크기의 테스트 이미지 바이트를 생성합니다."""
    mode = "RGBA" if fmt.upper() == "PNG" else "RGB"
    img = Image.new(mode, size, color=(12, 34, 56, 200) if mode == "RGBA" else (12, 34, 56))
    buf = BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


class Stage2SecurityTestCase(unittest.TestCase):
    """PF-006 ~ PF-011 서버 측 조치 완료 기준 통합 검증 테스트."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        cls.SessionTesting = sessionmaker(autocommit=False, autoflush=False, bind=cls.engine)
        Base.metadata.create_all(bind=cls.engine)

        def _override_get_db():
            db = cls.SessionTesting()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _override_get_db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        app.dependency_overrides.clear()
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
                    firebase_uid="firebase-uid-stage2",
                    provider=AuthProvider.GOOGLE,
                    email="stage2@example.com",
                    nickname="테스터",
                    birthdate=datetime(2015, 1, 1),
                    user_type=UserType.CHILD,
                )
            )
            db.add(
                Step(
                    step_id=1,
                    step_mission="테스트 스텝",
                    step_text="나",
                    step_character="나",
                    step_time=30,
                    step_type=WritingType.WORD,
                    step_tip="연습 팁",
                )
            )
            db.commit()
        finally:
            db.close()

        self.token = create_jwt_token("firebase-uid-stage2")
        self.headers = {"Authorization": f"Bearer {self.token}"}

    # ------------------------------------------------------------------
    # PF-006: JWT 강도 검증, Firebase 검증 클레임 우선, 로그아웃 Firebase 폐기
    # ------------------------------------------------------------------
    def test_pf006_weak_jwt_secret_or_bad_algorithm_refuses_startup(self) -> None:
        """JWT_SECRET_KEY가 32자 미만이거나 비허용 알고리즘이면 서버 기동(lifespan)이 거부되어야 합니다."""
        with patch.dict(os.environ, {"JWT_SECRET_KEY": "short-key", "JWT_ALGORITHM": "HS256"}):
            with self.assertRaises(ValueError):
                validate_startup_config()
            with self.assertRaises(ValueError):
                with TestClient(create_app()):
                    pass

        with patch.dict(
            os.environ,
            {
                "JWT_SECRET_KEY": "valid-length-secret-key-at-least-32-characters-long!",
                "JWT_ALGORITHM": "none",
            },
        ):
            with self.assertRaises(ValueError):
                validate_startup_config()

    def test_pf006_signup_prefers_verified_firebase_claims_and_logout_revokes_firebase(self) -> None:
        """회원가입 시 Firebase 검증 이메일·제공자가 클라이언트 위조값보다 우선하며 로그아웃 시 Firebase 폐기를 호출해야 합니다."""
        fake_decoded = {
            "uid": "firebase-new-uid-999",
            "email": "verified_real@gmail.com",
            "firebase": {"sign_in_provider": "google.com"},
        }
        with patch.object(auth_controller, "verify_firebase_token", return_value=fake_decoded):
            res = self.client.post(
                "/api/auth/signup",
                data={
                    "id_token": "fake-id-token",
                    "email": "spoofed@evil.example",
                    "nickname": "신규유저",
                    "birthdate": "2016-05-05T00:00:00",
                    "provider": "KAKAO",  # 클라이언트 위조 시도
                },
            )
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        self.assertEqual(body["email"], "verified_real@gmail.com")

        # DB에 실제 저장된 provider도 Firebase 검증 클레임(GOOGLE)으로 반영되었는지 확인
        db = self.SessionTesting()
        try:
            created = db.query(User).filter(User.firebase_uid == "firebase-new-uid-999").first()
            self.assertIsNotNone(created)
            self.assertEqual(created.email, "verified_real@gmail.com")
            self.assertEqual(created.provider, AuthProvider.GOOGLE)
        finally:
            db.close()

        # 로그아웃 시 JWT 폐기 + Firebase refresh token 폐기 동시 호출 확인
        with patch.object(auth_controller, "revoke_firebase_refresh_tokens", return_value=True) as mock_revoke:
            res_logout = self.client.post(
                "/api/auth/logout",
                headers={"Authorization": f"Bearer {body['jwt']}"},
            )
        self.assertEqual(res_logout.status_code, 200)
        mock_revoke.assert_called_once_with("firebase-new-uid-999")

    # ------------------------------------------------------------------
    # PF-007: 프로필 이미지 Pillow 검증·스트리밍 크기 제한·Host 헤더 인젝션 차단
    # ------------------------------------------------------------------
    def test_pf007_profile_upload_blocks_spoofed_html_oversize_and_host_injection(self) -> None:
        """위장 HTML 415 거부, 5MB 초과 413 거부, 해상도 초과 400 거부 및 X-Forwarded-Host 차단을 검증합니다."""
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"STATIC_PROFILE_DIR": tmpdir, "PUBLIC_BASE_URL": ""}):
                # 1) .jpg로 위장한 HTML 파일 -> 415 거부
                res_html = self.client.post(
                    "/api/user/uploadProfileImage/1",
                    files={"file": ("avatar.jpg", b"<html><script>alert(1)</script></html>", "image/jpeg")},
                    headers=self.headers,
                )
                self.assertEqual(res_html.status_code, 415)

                # 2) 5MB 초과 페이로드 -> 413 거부
                oversized_payload = b"A" * (5 * 1024 * 1024 + 1024)
                res_big = self.client.post(
                    "/api/user/uploadProfileImage/1",
                    files={"file": ("big.png", oversized_payload, "image/png")},
                    headers=self.headers,
                )
                self.assertEqual(res_big.status_code, 413)

                # 3) 2048px 초과 해상도 이미지 -> 400 거부
                huge_dim_bytes = _make_image_bytes("PNG", (2049, 100))
                res_dim = self.client.post(
                    "/api/user/uploadProfileImage/1",
                    files={"file": ("wide.png", huge_dim_bytes, "image/png")},
                    headers=self.headers,
                )
                self.assertEqual(res_dim.status_code, 400)

                # 4) 정상 PNG 업로드 + 악성 X-Forwarded-Host 주입 -> 외부 호스트 미저장, 안전 JPEG 재인코딩 확인
                valid_png = _make_image_bytes("PNG", (800, 600))
                injected_headers = {
                    **self.headers,
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-Host": "evil.example",
                    "Host": "evil.example",
                }
                res_ok = self.client.post(
                    "/api/user/uploadProfileImage/1",
                    files={"file": ("avatar.png", valid_png, "image/png")},
                    headers=injected_headers,
                )
                self.assertEqual(res_ok.status_code, 200, msg=res_ok.text)
                saved_url = res_ok.json()["data"]["profile_pic_url"]
                self.assertTrue(saved_url.startswith("/static/profile/"))
                self.assertTrue(saved_url.endswith(".jpg"))
                self.assertNotIn("evil.example", saved_url)

                # 저장된 파일이 실제 JPEG이며 512x512 이하로 리사이즈되었는지 확인
                saved_path = Path(tmpdir) / Path(saved_url).name
                self.assertTrue(saved_path.exists())
                with Image.open(saved_path) as saved_img:
                    self.assertEqual(saved_img.format, "JPEG")
                    self.assertLessEqual(saved_img.width, 512)
                    self.assertLessEqual(saved_img.height, 512)

    # ------------------------------------------------------------------
    # PF-008: 손글씨 평가 결과 단일 DB 트랜잭션 원자성 검증
    # ------------------------------------------------------------------
    def test_pf008_save_evaluation_outcome_is_atomic(self) -> None:
        """평가 결과 저장 중 DB 오류가 발생하면 MissionRecord와 Result 모두 롤백되어 부분 레코드가 0건이어야 합니다."""
        db = self.SessionTesting()
        try:
            with patch.object(db, "commit", side_effect=SQLAlchemyError("simulated commit failure")):
                with self.assertRaises(SQLAlchemyError):
                    save_evaluation_outcome(db=db, user_id=1, step_id=1, avg_score=85.0)

            self.assertEqual(db.query(MissionRecord).count(), 0)
            self.assertEqual(db.query(Result).count(), 0)

            # 정상 커밋 시 MissionRecord + Result가 원자적으로 함께 생성됨
            record = save_evaluation_outcome(db=db, user_id=1, step_id=1, avg_score=85.0)
            self.assertTrue(record.isCleared)
            self.assertIsNotNone(record.submission_time)
            self.assertEqual(db.query(MissionRecord).count(), 1)
            self.assertEqual(db.query(Result).count(), 1)
        finally:
            db.close()

    # ------------------------------------------------------------------
    # PF-009: 운영 환경 OpenAPI 비활성화, CORS 화이트리스트, Nginx 설정 검증
    # ------------------------------------------------------------------
    def test_pf009_production_openapi_disabled_and_cors_whitelist_enforced(self) -> None:
        """운영 설정에서 /docs·/openapi.json이 404이고 비허용 Origin에 CORS 헤더를 반환하지 않아야 합니다."""
        with patch.dict(
            os.environ,
            {
                "APP_ENV": "production",
                "CORS_ORIGINS": "https://app.songeul.example.com",
            },
        ):
            prod_app = create_app()
            with TestClient(prod_app) as prod_client:
                # OpenAPI 문서 3종 모두 404 차단
                for path in ("/docs", "/redoc", "/openapi.json"):
                    self.assertEqual(prod_client.get(path).status_code, 404, msg=f"{path} 노출됨")

                # 헬스체크 200 정상 응답
                self.assertEqual(prod_client.get("/health/live").status_code, 200)

                # 비허용 Origin 요청 -> Access-Control-Allow-Origin 미반환
                res_untrusted = prod_client.get(
                    "/health/live",
                    headers={"Origin": "https://untrusted.example"},
                )
                self.assertNotIn("access-control-allow-origin", res_untrusted.headers)

                # 허용 Origin 요청 -> 해당 Origin만 반환, credentials 미허용
                res_trusted = prod_client.get(
                    "/health/live",
                    headers={"Origin": "https://app.songeul.example.com"},
                )
                self.assertEqual(
                    res_trusted.headers.get("access-control-allow-origin"),
                    "https://app.songeul.example.com",
                )
                self.assertNotEqual(
                    res_trusted.headers.get("access-control-allow-credentials"),
                    "true",
                )

    def test_pf009_nginx_security_headers_and_tls_configured(self) -> None:
        """nginx.conf에 TLS 1.2+, 보안 헤더, server_tokens off 및 임의 $host 리다이렉트 제거가 반영되어 있어야 합니다."""
        nginx_text = (PROJECT_ROOT / "nginx.conf").read_text(encoding="utf-8")
        self.assertIn("server_tokens off;", nginx_text)
        self.assertIn("client_max_body_size 10m;", nginx_text)
        self.assertIn("ssl_protocols TLSv1.2 TLSv1.3;", nginx_text)
        self.assertIn("Strict-Transport-Security", nginx_text)
        self.assertIn("X-Content-Type-Options", nginx_text)
        self.assertIn("X-Frame-Options", nginx_text)
        self.assertIn("Content-Security-Policy", nginx_text)
        self.assertNotIn("return 301 https://$host", nginx_text)

    # ------------------------------------------------------------------
    # PF-011: Dockerfile, docker-compose.yml, CI 공급망 보안 설정 검증
    # ------------------------------------------------------------------
    def test_pf011_container_db_and_ci_supply_chain_hardened(self) -> None:
        """Dockerfile 비루트·Python 3.11·HEALTHCHECK, PG 16 로컬 바인딩, CI SHA 고정 및 최소 권한을 검증합니다."""
        dockerfile_text = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM python:3.11-slim", dockerfile_text)
        self.assertIn("USER appuser", dockerfile_text)
        self.assertIn("HEALTHCHECK", dockerfile_text)

        compose_text = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("image: postgres:16-alpine", compose_text)
        self.assertNotIn("image: postgres:13", compose_text)
        self.assertIn('"127.0.0.1:5435:5432"', compose_text)

        workflow_text = (PROJECT_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        self.assertIn("permissions:", workflow_text)
        self.assertIn("contents: read", workflow_text)
        self.assertIn("trivy-action@", workflow_text)
        self.assertIn("unittest discover", workflow_text)

        # 모든 GitHub Actions uses: 지시어가 40자리 16진수 커밋 SHA로 고정되어 있는지 검사
        uses_matches = re.findall(r"uses:\s*([^\s#]+)", workflow_text)
        self.assertGreaterEqual(len(uses_matches), 5)
        for action_ref in uses_matches:
            self.assertRegex(
                action_ref,
                r"^[^@]+@[0-9a-f]{40}$",
                msg=f"커밋 SHA로 고정되지 않은 Action 발견: {action_ref}",
            )


if __name__ == "__main__":
    unittest.main()
