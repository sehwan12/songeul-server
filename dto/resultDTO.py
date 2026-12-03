from pydantic import BaseModel, ConfigDict
from typing import Dict, List, Optional

from domain.typeEnum import UserType


class Offset(BaseModel):
    x: float
    y: float

# 공통 손글씨 채점 요청 베이스 DTO
class EvaluationRequestBase(BaseModel):
    """정규 미션 및 AI/자유 연습 채점 요청이 공유하는 필기 데이터 스키마."""

    user_id: int
    practice_text: str
    cell_images: Dict[str, List[str]]  # Base64 이미지 문자열 리스트
    detailed_strokecounts: Dict[str, List[int]]  # 각 글자에 대한 세부 획수
    firstandlast_stroke: Dict[str, List[Offset]]  # 각 획에 대한 첫 번째와 마지막 획의 좌표
    user_type: UserType


# Result 요청용 DTO(정규 미션 채점 요청을 위해 받는 데이터)
class ResultCreate(EvaluationRequestBase):
    """정규 커리큘럼 미션(Step) 채점 요청 스키마."""

    step_id: int


# AI 생성 텍스트/자유 연습 채점 요청 DTO (DB Step 비교 및 미션 기록 저장 생략)
class ResultFreeCreate(EvaluationRequestBase):
    """AI 생성 텍스트 등 자유 연습 채점 요청 스키마."""

    step_id: Optional[int] = None

# Result 응답용 DTO - 글자별 상세 결과
class CharacterResult(BaseModel):
    cell_index: int
    original_text: str
    score: int
    stage: str
    feedback: List[Optional[str]]
    recognized_text: str
    stage2_debug_state: Optional[str] = None  # 2차 스테이지 디버그 정보 (없을 수도 있음)
    stage3_debug_state: Optional[str] = None  # 3차 스테이지 디버그 정보 (없을 수도 있음)
    stage4_debug_state: Optional[str] = None  # 4차 스테이지 디버그 정보 (없을 수도 있음)


#  Result 응답용 DTO (최종 응답으로 사용할 메인 모델)
class ResultResponse(BaseModel):
    avg_score: float
    summary: List[str]
    feedback: List[List[Optional[str]]]
    results: List[CharacterResult] 
    model_config = ConfigDict(from_attributes=True)