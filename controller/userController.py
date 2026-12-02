"""
사용자 프로필 조회·수정·통계·프로필 사진 업로드 라우터 모듈.

모든 엔드포인트는 공용 JWT 인증(get_current_user)과 소유권 검증(verify_user_ownership)을 강제하며,
프로필 이미지 업로드는 공용 profileImageService를 재사용하여 Pillow 검증·재인코딩 및 Host 헤더 차단을 적용합니다.
"""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import get_db
from dependencies.auth import get_current_user, verify_user_ownership
from domain.user import User
from dto.statsDTO import StatsResponse
from dto.userDTO import UserResponse, UserUpdate
from service.profileImageService import save_validated_profile_image
from service.statsService import get_user_statistics
from service.userService import get_user_by_id, update_profile_pic, update_user

router = APIRouter()


# DB에서 해당 유저의 정보를 가져오는 함수
@router.get("/getProfile/{user_id}", response_model=UserResponse)
def get_userProfile_from_db(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    인증된 사용자 본인의 프로필 정보를 조회합니다.
    타인의 user_id로 요청 시 403 Forbidden을 반환합니다.
    """
    verify_user_ownership(current_user, user_id)

    record = get_user_by_id(db, current_user.user_id)
    if not record:
        raise HTTPException(status_code=404, detail="User not found")
    return record


# 해당 유저의 통계 정보를 가져오는 함수
@router.get("/stats/{user_id}", response_model=list[StatsResponse])
def get_user_stats(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    인증된 사용자 본인의 학습 통계 정보를 조회합니다.
    """
    verify_user_ownership(current_user, user_id)

    user = get_user_by_id(db, current_user.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    return get_user_statistics(db=db, user_id=current_user.user_id)


# 사용자 프로필 정보를 업데이트 하는 함수
@router.post("/updateProfile/{user_id}", response_model=UserResponse)
def update_user_profile(
    user_id: int,
    user_data: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    인증된 사용자 본인의 프로필 정보(닉네임, 생년월일, 유형)를 수정합니다.
    """
    verify_user_ownership(current_user, user_id)

    user = get_user_by_id(db, current_user.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Pydantic 모델을 dict로 변환하되, 명시적으로 설정된 값만 포함
    update_data = user_data.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="No update data provided")

    return update_user(db=db, user_id=current_user.user_id, **update_data)


# 프로필 사진을 업데이트 하는 함수
@router.post("/uploadProfileImage/{user_id}")
async def upload_profile_image(
    user_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    프로필 이미지를 안전하게 검증·재인코딩하여 저장하고 User.profile_pic(URL)을 갱신합니다.
    - 인증된 사용자 본인의 user_id에 대해서만 업로드를 허용합니다.
    - 허용 포맷: JPEG/PNG/WEBP (실제 이미지 매직바이트 검증), 최대 크기: 5MB
    - Host / X-Forwarded-Host 헤더를 신뢰하지 않고 PUBLIC_BASE_URL 또는 상대경로를 저장합니다.
    """
    verify_user_ownership(current_user, user_id)

    user = get_user_by_id(db, current_user.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    profile_url = await save_validated_profile_image(
        file=file,
        owner_key=str(current_user.user_id),
    )

    try:
        updated = update_profile_pic(db, current_user.user_id, profile_url)
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail="DB commit failed") from exc
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")

    return {"data": {"profile_pic_url": profile_url}}
