"""
JWT 인증, 토큰 폐기 및 리소스 소유권 검증 공용 의존성 모듈.

중앙 설정 모듈(config.py)의 JWT 강도·알고리즘 정책을 재사용하여
모든 개인 데이터 API 및 보호된 엔드포인트에서 동일한 방식으로 Bearer JWT를 검증합니다.
"""

from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any, Dict, Optional
from uuid import uuid4

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy.orm import Session

from config import (
    get_access_token_expire_minutes,
    get_jwt_algorithm,
    get_jwt_secret_key,
)
from database import get_db
from domain.user import User
from service.userService import get_user_by_firebase_uid

# Authorization 헤더에서 Bearer 토큰을 추출하는 공용 스킴
# 누락 시 FastAPI 기본 403 대신 RFC 6750 표준에 맞춰 401을 반환하도록 auto_error=False 사용
bearer_scheme = HTTPBearer(auto_error=False)

# 로그아웃된 토큰(jti)의 만료 시각(Unix timestamp)을 추적하는 스레드 안전 메모리 저장소
# 다중 워커/분산 환경 확장 시 Redis 등으로 교체할 수 있도록 인터페이스를 함수로 캡슐화함
_revoked_jti_lock = Lock()
_revoked_jti_store: Dict[str, float] = {}


def _load_jwt_runtime_settings() -> tuple[str, str, int]:
    """
    중앙 설정 모듈에서 JWT 비밀키·알고리즘·만료 시간을 검증 조회합니다.
    설정 오류가 있으면 500 Internal Server Error로 변환합니다.
    """
    try:
        return (
            get_jwt_secret_key(),
            get_jwt_algorithm(),
            get_access_token_expire_minutes(),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"서버 인증 설정이 올바르지 않습니다: {exc}",
        ) from exc


def _purge_expired_revocations(now_ts: Optional[float] = None) -> None:
    """
    이미 만료 시각이 지난 jti 항목을 메모리 저장소에서 정리합니다.
    호출자는 _revoked_jti_lock을 획득한 상태여야 합니다.
    """
    current_ts = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
    expired_keys = [jti for jti, exp_ts in _revoked_jti_store.items() if exp_ts <= current_ts]
    for jti in expired_keys:
        _revoked_jti_store.pop(jti, None)


def revoke_token_jti(jti: str, exp_timestamp: Optional[float] = None) -> None:
    """
    로그아웃 등으로 폐기된 토큰의 jti를 블랙리스트에 등록합니다.
    """
    if not jti:
        return
    try:
        expire_minutes = get_access_token_expire_minutes()
    except ValueError:
        expire_minutes = 60
    default_exp = (datetime.now(timezone.utc) + timedelta(minutes=expire_minutes)).timestamp()
    target_exp = float(exp_timestamp) if exp_timestamp is not None else default_exp
    with _revoked_jti_lock:
        _purge_expired_revocations()
        _revoked_jti_store[jti] = target_exp


def is_token_revoked(jti: Optional[str]) -> bool:
    """
    전달받은 jti가 폐기 목록에 포함되어 있는지 확인합니다.
    """
    if not jti:
        return False
    now_ts = datetime.now(timezone.utc).timestamp()
    with _revoked_jti_lock:
        _purge_expired_revocations(now_ts)
        exp_ts = _revoked_jti_store.get(jti)
        return exp_ts is not None and exp_ts > now_ts


def create_jwt_token(firebase_uid: str) -> str:
    """
    Firebase UID를 주체(sub)로 하는 서명된 JWT 액세스 토큰을 생성합니다.
    토큰 폐기 추적을 위해 고유 식별자(jti)와 발급 시각(iat)을 함께 포함합니다.
    """
    secret_key, algorithm, expire_minutes = _load_jwt_runtime_settings()
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=expire_minutes)
    to_encode = {
        "sub": firebase_uid,
        "jti": uuid4().hex,
        "iat": now,
        "exp": expire,
    }
    return jwt.encode(to_encode, secret_key, algorithm=algorithm)


def decode_jwt_token(token: str) -> Dict[str, Any]:
    """
    JWT 문자열의 서명·만료 시각·필수 클레임(sub) 및 폐기 여부를 검증하고 페이로드를 반환합니다.
    검증에 실패하면 401 Unauthorized 예외를 발생시킵니다.
    """
    auth_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="유효하지 않거나 만료된 토큰입니다.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token or not token.strip():
        raise auth_error

    secret_key, algorithm, _ = _load_jwt_runtime_settings()

    try:
        payload = jwt.decode(
            token,
            secret_key,
            algorithms=[algorithm],
            options={"require": ["sub", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise auth_error from exc

    uid = payload.get("sub")
    jti = payload.get("jti")
    if not isinstance(uid, str) or not uid.strip():
        raise auth_error
    if is_token_revoked(jti):
        raise auth_error

    return payload


def extract_bearer_token(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> str:
    """
    HTTP Authorization 헤더에서 Bearer 토큰 문자열을 추출합니다.
    헤더가 누락되었거나 Bearer 스킴이 아니면 401 Unauthorized 예외를 발생시킵니다.
    """
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="인증 토큰이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return credentials.credentials


def get_current_user(
    token: str = Depends(extract_bearer_token),
    db: Session = Depends(get_db),
) -> User:
    """
    Bearer JWT를 검증하여 현재 요청을 보낸 DB User 엔티티를 반환하는 공용 FastAPI 의존성입니다.
    """
    payload = decode_jwt_token(token)
    uid = payload["sub"]

    user = get_user_by_firebase_uid(db, uid)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="인증된 사용자를 찾을 수 없습니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def verify_user_ownership(current_user: User, target_user_id: int) -> None:
    """
    인증된 사용자(current_user)가 요청된 대상(target_user_id)의 소유자인지 검증합니다.
    타인의 리소스에 접근하려 할 경우 403 Forbidden 예외를 발생시켜 IDOR/BOLA를 차단합니다.
    """
    if current_user.user_id != target_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="권한이 없습니다: 본인의 리소스만 접근할 수 있습니다.",
        )
