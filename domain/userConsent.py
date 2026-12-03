"""
사용자 약관·개인정보처리방침 및 만 14세 미만 법정대리인 동의 이력 ORM 모델.

회원가입 시 앱이 전송하는 동의 내역(terms_agreed, privacy_agreed, policy_version,
agreed_at, is_under_14, guardian_consent, guardian_name, guardian_contact)을
법적 감사 추적 및 약관 개정 재동의 판단을 위해 영구 저장합니다.
"""

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from . import Base


class UserConsent(Base):
    """사용자별 약관·개인정보 및 법정대리인 동의 이력 테이블."""

    __tablename__ = "user_consents"

    consent_id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    terms_agreed = Column(Boolean, nullable=False)
    privacy_agreed = Column(Boolean, nullable=False)
    policy_version = Column(String(50), nullable=False)
    agreed_at = Column(DateTime, nullable=False)
    is_under_14 = Column(Boolean, nullable=False, default=False)
    guardian_consent = Column(Boolean, nullable=True)
    guardian_name = Column(String(100), nullable=True)
    guardian_contact = Column(String(100), nullable=True)
    created_at = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )

    user = relationship("User", back_populates="consents")
