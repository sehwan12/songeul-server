"""
Gemini AI 글쓰기 연습 텍스트 생성 요청 DTO 모듈.

프롬프트 인젝션 및 비정상 과다 생성을 차단하기 위해
형식(form) 화이트리스트, 길이 상한(1~20자), 조건(con) 문자 패턴을 엄격히 검증합니다.
"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# 허용되는 생성 형식 화이트리스트 (앱 Enum 및 한글 표기 호환)
AllowedTextForm = Literal["PHONEME", "WORD", "SENTENCE", "글자", "단어", "문장"]

# 한글/자모/숫자/기본 구두점('~' 포함) 및 단일 공백만 허용 (영문 지시문·개행·제어문자 차단)
SAFE_CONDITION_PATTERN = r"^[가-힣ㄱ-ㅎㅏ-ㅣ0-9 ,./()~]+$"


class TextRequest(BaseModel):
    """글쓰기 연습 텍스트 생성 요청 스키마."""

    form: AllowedTextForm = Field(
        ...,
        description="생성할 텍스트 형식 (PHONEME, WORD, SENTENCE, 글자, 단어, 문장 중 하나)",
    )
    length: int = Field(
        ...,
        ge=1,
        le=20,
        description="생성할 텍스트 글자 수 (1~20자)",
    )
    con: str = Field(
        ...,
        min_length=1,
        max_length=60,
        pattern=SAFE_CONDITION_PATTERN,
        description="한글 학습 조건 문구 (1~60자, 영문/제어문자/개행 불가)",
    )

    @field_validator("con", mode="before")
    @classmethod
    def strip_condition_whitespace(cls, value: object) -> object:
        """
        조건 문자열의 앞뒤 공백을 제거합니다.
        공백만으로 이루어진 문자열이 들어오면 min_length=1 검증에서 422 오류로 거부됩니다.
        """
        if isinstance(value, str):
            return value.strip()
        return value
