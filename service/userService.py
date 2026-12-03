from datetime import datetime, timezone
from typing import Any, Dict, Optional
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from domain.user import User
from domain.userConsent import UserConsent


def _to_naive_utc(dt: Optional[datetime]) -> datetime:
    """timezone-aware datetime을 UTC naive datetime으로 정규화합니다."""
    if dt is None:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def create_user(
    db: Session,
    consent_data: Optional[Dict[str, Any]] = None,
    **kwargs,
) -> User:
    """
    신규 사용자를 생성하고, 동의 이력(consent_data)이 제공되면 동일 트랜잭션으로 함께 저장합니다.
    """
    try:
        user = User(**kwargs)
        db.add(user)
        if consent_data is not None:
            db.flush()  # user.user_id 발급 후 외래키로 연결
            consent = UserConsent(
                user_id=user.user_id,
                terms_agreed=bool(consent_data["terms_agreed"]),
                privacy_agreed=bool(consent_data["privacy_agreed"]),
                policy_version=consent_data["policy_version"],
                agreed_at=_to_naive_utc(consent_data.get("agreed_at")),
                is_under_14=bool(consent_data.get("is_under_14", False)),
                guardian_consent=consent_data.get("guardian_consent"),
                guardian_name=consent_data.get("guardian_name"),
                guardian_contact=consent_data.get("guardian_contact"),
            )
            db.add(consent)
        db.commit()
        db.refresh(user)
        return user
    except SQLAlchemyError:
        db.rollback()
        raise  # 혹은 적절한 커스텀 예외로 변환


def update_user(db: Session, user_id: int, **kwargs) -> Optional[User]:
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        return None

    for key, value in kwargs.items():
        setattr(user, key, value)

    try:
        db.commit()
        db.refresh(user)
        return user
    except SQLAlchemyError:
        db.rollback()
        raise


def get_user_by_firebase_uid(db: Session, uid: str) -> Optional[User]:
    return db.query(User).filter(User.firebase_uid == uid).first()


def get_user_by_id(db: Session, user_id: int) -> Optional[User]:
    return db.query(User).filter(User.user_id == user_id).first()


def update_profile_pic(db: Session, user_id: int, url: str) -> Optional[User]:
    """
    User.profile_pic 전용 업데이트 함수.
    성공 시 갱신된 User를 반환하고, 대상이 없으면 None을 반환합니다.
    트랜잭션 에러 시 SQLAlchemyError를 상위로 전파합니다.
    """
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        return None
    user.profile_pic = url
    try:
        db.commit()
        db.refresh(user)
        return user
    except SQLAlchemyError:
        db.rollback()
        raise
