"""
커리큘럼(Step/Practice) 및 사용자 미션 기록 조회 라우터 모듈.

- 공개 커리큘럼(/step, /practice)은 비인증 조회를 유지하되 DB 오류 시 200 [] 은닉 없이
  전역 예외 핸들러로 500 표준 오류를 전파합니다.
- 개인 미션 기록(/missionrecords/{user_id})은 공용 JWT 인증 및 소유권 검증을 강제합니다.
"""

from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database import get_db
from dependencies.auth import get_current_user, verify_user_ownership
from domain.missionRecord import MissionRecord
from domain.practice import Practice
from domain.step import Step
from domain.user import User
from dto.PracticeSchema import PracticeSchema
from dto.StepSchema import StepSchema
from dto.missionRecordSchema import MissionRecordSchema

router = APIRouter()


@router.get("/step", response_model=List[StepSchema])
def get_step_list_from_db(db: Session = Depends(get_db)):
    """DB에서 전체 학습 단계(Step) 목록을 오름차순으로 조회합니다."""
    return db.query(Step).order_by(Step.step_id.asc()).all()


@router.get("/practice", response_model=List[PracticeSchema])
def get_practice_list_from_db(db: Session = Depends(get_db)):
    """DB에서 전체 연습 항목(Practice) 목록을 오름차순으로 조회합니다."""
    return db.query(Practice).order_by(Practice.practice_id.asc()).all()


@router.get("/missionrecords/{user_id}", response_model=List[MissionRecordSchema])
def get_mission_records_for_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    인증된 사용자 본인의 mission record 리스트를 반환합니다.
    타인의 user_id로 요청 시 403 Forbidden을 반환하며, DB 장애 시 예외를 은닉하지 않고 전파합니다.
    """
    verify_user_ownership(current_user, user_id)

    return (
        db.query(MissionRecord)
        .filter(MissionRecord.user_id == current_user.user_id)
        .order_by(MissionRecord.step_id.asc())
        .all()
    )
