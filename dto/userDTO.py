from fastapi import Form
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional
from datetime import datetime
from domain.typeEnum import AuthProvider, UserType

# User 관련 dto들

class UserCreate(BaseModel):
    """회원가입 요청 DTO (약관·개인정보 및 만 14세 미만 법정대리인 동의 이력 포함)."""

    id_token: str
    email: str
    nickname: str
    profile_pic: Optional[str] = None
    birthdate: datetime
    provider: AuthProvider
    terms_agreed: Optional[bool] = None
    privacy_agreed: Optional[bool] = None
    policy_version: Optional[str] = Field(default=None, max_length=50)
    agreed_at: Optional[datetime] = None
    is_under_14: Optional[bool] = None
    guardian_consent: Optional[bool] = None
    guardian_name: Optional[str] = Field(default=None, max_length=100)
    guardian_contact: Optional[str] = Field(default=None, max_length=100)

    @classmethod
    def as_form(
        cls,
        id_token: str = Form(...),
        email: str = Form(...),
        nickname: str = Form(...),
        birthdate: datetime = Form(...),
        provider: AuthProvider = Form(...),
        profile_pic: Optional[str] = Form(None),
        terms_agreed: Optional[bool] = Form(None),
        privacy_agreed: Optional[bool] = Form(None),
        policy_version: Optional[str] = Form(None),
        agreed_at: Optional[datetime] = Form(None),
        is_under_14: Optional[bool] = Form(None),
        guardian_consent: Optional[bool] = Form(None),
        guardian_name: Optional[str] = Form(None),
        guardian_contact: Optional[str] = Form(None),
    ):
        return cls(
            id_token=id_token,
            email=email,
            nickname=nickname,
            birthdate=birthdate,
            provider=provider,
            profile_pic=profile_pic,
            terms_agreed=terms_agreed,
            privacy_agreed=privacy_agreed,
            policy_version=policy_version,
            agreed_at=agreed_at,
            is_under_14=is_under_14,
            guardian_consent=guardian_consent,
            guardian_name=guardian_name,
            guardian_contact=guardian_contact,
        )

# User 응답용 DTO(ex. 마이페이지)
class UserResponse(BaseModel):
    user_id: int
    email: str
    nickname: str
    profile_pic: Optional[str]
    birthdate: datetime
    user_type: UserType
    model_config = ConfigDict(from_attributes=True)

class UserUpdate(BaseModel):
    nickname: Optional[str] = None
    birthdate: Optional[datetime] = None
    user_type: Optional[UserType] = None
