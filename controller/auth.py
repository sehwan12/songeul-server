"""
인증(로그인·회원가입·로그아웃) 라우터 모듈.

- 로그인·회원가입 시 Firebase ID 토큰을 검증하고, 검증된 Firebase 클레임(email, sign_in_provider)을
  클라이언트 입력보다 우선 신뢰합니다.
- 프로필 이미지는 공용 profileImageService를 통해 스트리밍 크기 제한·Pillow 재인코딩을 거칩니다.
- 로그아웃 시 서버 JWT(jti) 블랙리스트 등록과 Firebase Refresh Token 폐기를 함께 수행합니다.
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from dependencies.auth import (
    create_jwt_token,
    decode_jwt_token,
    extract_bearer_token,
    revoke_token_jti,
)
from domain.typeEnum import AuthProvider
from dto.authDTO import AuthResponse
from dto.userDTO import UserCreate
from firebase import revoke_firebase_refresh_tokens, verify_firebase_token
from service.profileImageService import save_validated_profile_image
from service.userService import create_user, get_user_by_firebase_uid

router = APIRouter()


class TokenPayload(BaseModel):
    """Firebase ID 토큰 전달용 로그인 요청 스키마."""

    id_token: str


def _resolve_verified_provider(
    decoded_token: Dict[str, Any],
    fallback_provider: AuthProvider,
) -> AuthProvider:
    """
    Firebase 검증 토큰의 firebase.sign_in_provider 클레임을 우선 매핑하여
    클라이언트의 소셜 로그인 제공자 위조를 방지합니다.
    """
    firebase_meta = decoded_token.get("firebase")
    sign_in_provider = ""
    if isinstance(firebase_meta, dict):
        sign_in_provider = str(firebase_meta.get("sign_in_provider") or "").lower()

    if sign_in_provider == "google.com":
        return AuthProvider.GOOGLE
    if sign_in_provider == "apple.com":
        return AuthProvider.APPLE
    if "kakao" in sign_in_provider:
        return AuthProvider.KAKAO
    if "naver" in sign_in_provider:
        return AuthProvider.NAVER

    # 커스텀 토큰 등 명시적 소셜 클레임이 없는 경우에만 요청 값 사용
    return fallback_provider


@router.post("/login", response_model=AuthResponse)
def login(payload: TokenPayload, db: Session = Depends(get_db)):
    """Firebase ID 토큰을 검증하고 기존 사용자에게 서버 JWT를 발급합니다."""
    # 1) Firebase ID 토큰 검증
    decoded = verify_firebase_token(payload.id_token)
    if not decoded:
        raise HTTPException(status_code=401, detail="유효하지 않은 토큰입니다.")
    uid = decoded["uid"]

    # 2) 기존 사용자 조회
    user = get_user_by_firebase_uid(db, uid)
    if not user:
        raise HTTPException(status_code=404, detail="유저를 찾을 수 없습니다.")

    # 3) 로그인 성공: JWT 발급 후 사용자 정보 + 토큰 반환
    new_jwt = create_jwt_token(user.firebase_uid)
    return AuthResponse(
        user_id=user.user_id,
        firebase_uid=user.firebase_uid,
        provider=user.provider,
        email=user.email,
        nickname=user.nickname,
        birthdate=user.birthdate,
        profile_pic=user.profile_pic,
        user_type=user.user_type,
        jwt=new_jwt,
    )


@router.post("/signup", response_model=AuthResponse)
async def signup(
    payload: UserCreate = Depends(UserCreate.as_form),
    file: UploadFile | None = File(None),  # 선택적 프로필 이미지 파일
    db: Session = Depends(get_db),
):
    """
    Firebase ID 토큰 검증 후 신규 사용자를 생성하고 서버 JWT를 발급합니다.
    이메일·소셜 제공자는 검증된 Firebase 토큰 클레임을 우선 신뢰합니다.
    """
    # 1) Firebase 토큰 검증
    decoded = verify_firebase_token(payload.id_token)
    if not decoded:
        raise HTTPException(status_code=401, detail="유효하지 않은 토큰입니다.")
    uid = decoded["uid"]

    # 2) 중복 가입 확인
    existing = get_user_by_firebase_uid(db, uid)
    if existing:
        raise HTTPException(status_code=400, detail="이미 가입된 계정입니다.")

    # 3) 검증된 Firebase 클레임 우선 추출 (클라이언트 임의 변조 차단)
    verified_email = decoded.get("email") or payload.email
    verified_provider = _resolve_verified_provider(decoded, payload.provider)

    # 4) 선택적 프로필 이미지 안전 검증·재인코딩·저장 (Host 헤더 신뢰 금지)
    profile_url = None
    if file is not None:
        profile_url = await save_validated_profile_image(file=file, owner_key=uid)

    # 5) 사용자 생성
    new_user = create_user(
        db,
        firebase_uid=uid,
        provider=verified_provider,
        email=verified_email,
        nickname=payload.nickname,
        birthdate=payload.birthdate,
        profile_pic=profile_url,
    )

    # 6) JWT 발급 및 응답
    new_jwt = create_jwt_token(new_user.firebase_uid)
    return AuthResponse(
        user_id=new_user.user_id,
        firebase_uid=new_user.firebase_uid,
        provider=new_user.provider,
        email=new_user.email,
        nickname=new_user.nickname,
        birthdate=new_user.birthdate,
        profile_pic=new_user.profile_pic,
        user_type=new_user.user_type,
        jwt=new_jwt,
    )


@router.post("/logout")
async def logout(token: str = Depends(extract_bearer_token)):
    """
    현재 요청의 Bearer JWT를 검증한 뒤 jti 블랙리스트에 등록하고,
    Firebase Refresh Token도 함께 폐기합니다.
    """
    decoded = decode_jwt_token(token)
    uid = decoded.get("sub")
    jti = decoded.get("jti")
    exp = decoded.get("exp")

    if jti:
        revoke_token_jti(jti, exp_timestamp=exp)
    if uid:
        revoke_firebase_refresh_tokens(uid)

    return {"message": "Logged out successfully"}
