from datetime import datetime
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from dto.resultDTO import ResultCreate
from domain.missionRecord import MissionRecord
from domain.result import Result

#mission record 객체 생성
def create_mission_record(db: Session, payload: ResultCreate) -> MissionRecord:
    mission_record = MissionRecord(
        user_id=payload.user_id,
        step_id=payload.step_id,  
        isCleared=False, 
        submission_time=None,  
        result=None  
    )

    db.add(mission_record)
    db.commit()
    db.refresh(mission_record)
    return mission_record

# 미션 아이디로 기록 가져오기
def get_mission_record(db: Session, mission_id: int) -> MissionRecord:
    return db.query(MissionRecord).filter(MissionRecord.mission_id == mission_id).first()

# 유저별 기록 가져오기
def get_user_mission_records(db: Session, user_id: int) -> list[MissionRecord]:
    return db.query(MissionRecord).filter(MissionRecord.user_id == user_id).all()

# 제출 시간 업데이트
def update_submission_time(db: Session, mission_id: int) -> MissionRecord:
    mission_record = db.query(MissionRecord).filter(MissionRecord.mission_id == mission_id).first()
    if mission_record:
        mission_record.submission_time = datetime.now()
        db.commit()
        db.refresh(mission_record)
    return mission_record

# 기준점수 이상시 미션 클리어 처리
def clear_mission_record(db: Session, mission_id: int) -> MissionRecord:
    mission_record = db.query(MissionRecord).filter(MissionRecord.mission_id == mission_id).first()
    if mission_record:
        mission_record.isCleared = True
        db.commit()
        db.refresh(mission_record)
    return mission_record


def save_evaluation_outcome(
    db: Session,
    user_id: int,
    step_id: int,
    avg_score: float,
    passing_score: float = 60.0,
) -> MissionRecord:
    """
    손글씨 평가 완료 후 MissionRecord와 Result를 단일 DB 트랜잭션으로 원자적 저장합니다.
    중간 오류 발생 시 전체 롤백하여 부분 레코드(고아 MissionRecord) 생성을 원천 방지합니다.
    """
    try:
        mission_record = MissionRecord(
            user_id=user_id,
            step_id=step_id,
            isCleared=avg_score >= passing_score,
            submission_time=datetime.now(),
        )
        db.add(mission_record)
        db.flush()  # mission_id 생성 후 동일 트랜잭션 내에서 Result 연결

        result = Result(
            mission_id=mission_record.mission_id,
            score=avg_score,
        )
        db.add(result)
        db.commit()
        db.refresh(mission_record)
        return mission_record
    except SQLAlchemyError:
        db.rollback()
        raise
