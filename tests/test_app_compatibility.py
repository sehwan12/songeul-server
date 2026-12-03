"""
songeul-app ↔ songeul-server 연동 호환성 회귀 테스트 스위트.

1. 단독 모음('ㅏ' 등) 자모별 획수 규격([0, 획수, 0])이 Flutter 클라이언트와 일치하는지 검증합니다.
2. 앱의 AI 텍스트 생성 조건 목록(물결표 '~' 포함)이 TextRequest 검증을 통과하는지 검증합니다.
3. AI/자유 연습 채점 엔드포인트(/api/step/evaluate/free)가 인증·소유권 검증 후
   DB Step 비교 및 MissionRecord 저장 없이 채점 결과를 반환하는지 검증합니다.
"""

import base64
from datetime import datetime
from io import BytesIO
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-app-compat-tests-32bytes!!"
os.environ["JWT_ALGORITHM"] = "HS256"
os.environ["JWT_ACCESS_EXPIRE_MINUTES"] = "60"

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import controller.auth as auth_controller
from database import get_db
from dependencies.auth import create_jwt_token
from domain import Base
from domain.missionRecord import MissionRecord
from domain.result import Result
from domain.typeEnum import AuthProvider, UserType
from domain.user import User
from domain.userConsent import UserConsent
from dto.generatorDTO import TextRequest
from dto.resultDTO import Offset, ResultCreate
from main import create_app
from service.handwritingSubmissionService import validate_submission


def _make_png_b64(size=(64, 64)) -> str:
    """테스트용 유효 PNG 이미지를 Base64 문자열로 생성합니다."""
    buf = BytesIO()
    Image.new("RGBA", size, (255, 255, 255, 255)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class AppCompatibilityTestCase(unittest.TestCase):
    """songeul-app 클라이언트와의 API 계약 호환성을 검증합니다."""

    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=cls.engine)
        cls.TestingSessionLocal = sessionmaker(
            autocommit=False,
            autoflush=False,
            bind=cls.engine,
        )

        def override_get_db():
            db = cls.TestingSessionLocal()
            try:
                yield db
            finally:
                db.close()

        cls.app = create_app()
        cls.app.dependency_overrides[get_db] = override_get_db
        cls.client = TestClient(cls.app)

    def setUp(self):
        with self.TestingSessionLocal() as db:
            db.query(UserConsent).delete()
            db.query(Result).delete()
            db.query(MissionRecord).delete()
            db.query(User).delete()
            user = User(
                user_id=1,
                firebase_uid="compat-uid-1",
                provider=AuthProvider.GOOGLE,
                email="compat@example.com",
                nickname="호환테스트",
                birthdate=datetime(2000, 1, 1),
                user_type=UserType.ADULT,
            )
            db.add(user)
            db.commit()
        self.token = create_jwt_token("compat-uid-1")
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_standalone_vowel_uses_middle_jamo_slot_matching_flutter(self):
        """단독 모음('ㅏ')은 Flutter와 동일하게 [0, 획수, 0] 규격으로 검증을 통과해야 합니다."""
        png = _make_png_b64()
        payload = ResultCreate(
            user_id=1,
            step_id=1,
            practice_text="ㅏ",
            cell_images={"0": [png, png]},
            detailed_strokecounts={"0": [0, 2, 0]},
            firstandlast_stroke={
                "0": [
                    Offset(x=0.1, y=0.1),
                    Offset(x=0.1, y=0.9),
                    Offset(x=0.1, y=0.5),
                    Offset(x=0.6, y=0.5),
                ]
            },
            user_type=UserType.ADULT,
        )
        cells = validate_submission(payload, "ㅏ")
        self.assertEqual(cells["0"], ("ㅏ", [0, 2, 0]))

    def test_ai_text_conditions_with_tilde_pass_dto_validation(self):
        """앱의 generated_request_list에 포함된 '2~3글자' 조건이 TextRequest 검증을 통과해야 합니다."""
        req = TextRequest(
            form="WORD",
            length=2,
            con="모든 글자에 받침이 없는 2~3글자 단어",
        )
        self.assertEqual(req.length, 2)
        self.assertIn("~", req.con)

    def test_evaluate_free_endpoint_scores_without_persisting_mission_record(self):
        """자유 연습 채점(/api/step/evaluate/free)은 DB Step 없이 채점하고 MissionRecord를 남기지 않아야 합니다."""
        png = _make_png_b64()
        payload = {
            "user_id": 1,
            "practice_text": "가",
            "cell_images": {"0": [png, png, png]},
            "detailed_strokecounts": {"0": [1, 2, 0]},
            "firstandlast_stroke": {
                "0": [
                    {"x": 0.1, "y": 0.1},
                    {"x": 0.4, "y": 0.4},
                    {"x": 0.5, "y": 0.1},
                    {"x": 0.5, "y": 0.8},
                    {"x": 0.5, "y": 0.5},
                    {"x": 0.8, "y": 0.5},
                ]
            },
            "user_type": "ADULT",
        }
        mock_return = (
            88.5,
            ["", "", "", ""],
            [["잘 썼습니다."]],
            [
                {
                    "cell_index": 0,
                    "original_text": "가",
                    "score": 88,
                    "stage": "0000",
                    "feedback": ["잘 썼습니다."],
                    "recognized_text": "완벽 => 가",
                }
            ],
        )

        with patch("controller.evaluation._run_ocr_and_scoring", return_value=mock_return):
            res = self.client.post("/api/step/evaluate/free", json=payload, headers=self.headers)

        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["avg_score"], 88.5)
        self.assertEqual(len(body["results"]), 1)

        with self.TestingSessionLocal() as db:
            self.assertEqual(db.query(MissionRecord).count(), 0)
            self.assertEqual(db.query(Result).count(), 0)

    def test_signup_persists_terms_and_guardian_consent(self):
        """회원가입 시 약관·개인정보 및 만 14세 미만 법정대리인 동의 이력이 user_consents에 저장되어야 합니다."""
        fake_decoded = {
            "uid": "under14-uid-001",
            "email": "child@example.com",
            "firebase": {"sign_in_provider": "google.com"},
        }
        with patch.object(auth_controller, "verify_firebase_token", return_value=fake_decoded):
            res = self.client.post(
                "/api/auth/signup",
                data={
                    "id_token": "fake-id-token",
                    "email": "child@example.com",
                    "nickname": "아동유저",
                    "birthdate": "2016-05-05T00:00:00",
                    "provider": "GOOGLE",
                    "terms_agreed": "true",
                    "privacy_agreed": "true",
                    "policy_version": "2026-12-03",
                    "agreed_at": "2026-12-03T08:00:00Z",
                    "is_under_14": "true",
                    "guardian_consent": "true",
                    "guardian_name": "홍보호자",
                    "guardian_contact": "010-1234-5678",
                },
            )
        self.assertEqual(res.status_code, 200, msg=res.text)
        user_id = res.json()["user_id"]

        with self.TestingSessionLocal() as db:
            consent = db.query(UserConsent).filter(UserConsent.user_id == user_id).first()
            self.assertIsNotNone(consent)
            self.assertTrue(consent.terms_agreed)
            self.assertTrue(consent.privacy_agreed)
            self.assertEqual(consent.policy_version, "2026-12-03")
            self.assertTrue(consent.is_under_14)
            self.assertTrue(consent.guardian_consent)
            self.assertEqual(consent.guardian_name, "홍보호자")
            self.assertEqual(consent.guardian_contact, "010-1234-5678")

    def test_signup_rejects_under14_without_guardian_consent(self):
        """만 14세 미만 가입 시 법정대리인 동의 또는 보호자 정보가 누락되면 422를 반환해야 합니다."""
        fake_decoded = {
            "uid": "under14-uid-002",
            "email": "child2@example.com",
            "firebase": {"sign_in_provider": "google.com"},
        }
        with patch.object(auth_controller, "verify_firebase_token", return_value=fake_decoded):
            res = self.client.post(
                "/api/auth/signup",
                data={
                    "id_token": "fake-id-token",
                    "email": "child2@example.com",
                    "nickname": "아동유저2",
                    "birthdate": "2016-05-05T00:00:00",
                    "provider": "GOOGLE",
                    "terms_agreed": "true",
                    "privacy_agreed": "true",
                    "policy_version": "2026-12-03",
                    "is_under_14": "true",
                    "guardian_consent": "false",
                },
            )
        self.assertEqual(res.status_code, 422, msg=res.text)


if __name__ == "__main__":
    unittest.main()
