"""
AI 손글씨 평가 라우터 모듈.

- 공용 JWT 인증(get_current_user)과 소유권 검증(verify_user_ownership)으로 타인 대리 제출을 차단합니다.
- Base64 PNG 포맷·크기·해상도 제한을 거친 입력만 허용합니다.
- CPU 집약적 EasyOCR 추론과 점수 계산은 run_in_threadpool + asyncio.Semaphore로 격리하여
  FastAPI 이벤트 루프 블로킹(DoS)을 방지합니다.
- 평가 결과(MissionRecord + Result)는 단일 DB 트랜잭션으로 원자적 커밋합니다.
"""

import asyncio
from threading import Lock
from typing import Any, Dict, List, Tuple

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from aiModel.utils.font_score_utils import evaluate_character
from aiModel.utils.image_utils import decode_base64_image_list, merge_images
from aiModel.utils.model_integrity import verify_easyocr_model_cache
from aiModel.utils.stroke_utils import count_jamo_matches, extract_letters, has_jongseung
from database import get_db
from dependencies.auth import get_current_user, verify_user_ownership
from domain.step import Step
from domain.user import User
from dto.resultDTO import EvaluationRequestBase, ResultCreate, ResultFreeCreate, ResultResponse
from service.handwritingSubmissionService import (
    validate_free_submission,
    validate_submission,
)
from service.missionRecordService import save_evaluation_outcome
from service.userService import get_user_by_id

router = APIRouter()

# EasyOCR 모델 지연 초기화 인스턴스 및 스레드 안전 초기화 락
reader = None
_reader_lock = Lock()

# 단일 워커 환경에서 CPU 집약적 추론 동시 실행 수를 제한하여 전체 서버 응답 불능(DoS) 방지
MAX_CONCURRENT_EVALUATIONS = 2
_evaluation_semaphore = asyncio.Semaphore(MAX_CONCURRENT_EVALUATIONS)

PASSING_SCORE = 60.0


MODEL_CACHE_DIR = "./.easyocr_cache"


def _get_ocr_reader():
    """
    EasyOCR 모델 가중치의 SHA-256 무결성을 검증한 뒤 런타임 다운로드 없이
    스레드 안전하게 Reader를 지연 초기화합니다.
    """
    global reader
    if reader is not None:
        return reader

    with _reader_lock:
        if reader is None:
            verify_easyocr_model_cache(MODEL_CACHE_DIR)
            from aiModel import easyocr_mk2 as easyocr  # 수정된 easyocr 모듈 지연 임포트

            reader = easyocr.Reader(
                ["ko"],
                gpu=False,  # GPU 대신 CPU만 사용
                model_storage_directory=MODEL_CACHE_DIR,
                download_enabled=False,  # 런타임 중 미검증 외부 모델 다운로드 원천 차단
                verbose=False,
            )
    return reader


def _run_ocr_and_scoring(
    cells: Dict[str, Tuple[str, List[int]]],
    decoded_cells: Dict[str, list],
    payload: EvaluationRequestBase,
) -> tuple[float, List[str], List[List[str | None]], List[Dict[str, Any]]]:
    """
    CPU 집약적 이미지 병합·EasyOCR 추론·4단계 평가 점수 산출을 동기 함수로 분리합니다.
    FastAPI 이벤트 루프를 점유하지 않도록 반드시 run_in_threadpool을 통해 호출합니다.
    """
    ocr_reader = _get_ocr_reader()

    results: List[Dict[str, Any]] = []
    summary = ["", "", "", ""]  # 각 단계별 실패 글자 요약

    for cell_id, (practice_syllabus, stroke_counts) in cells.items():
        images = decoded_cells[cell_id]
        stroke_points = payload.firstandlast_stroke[cell_id]
        user_type = payload.user_type

        # 1) 개별 획 이미지를 한 글자 PNG 바이트로 병합
        img_bytes = merge_images(images)

        # 2) 1차 OCR 추론
        ocr_results = ocr_reader.readtext(img_bytes, detail=0, decoder="greedy")
        passed_ocr = False
        recognized_text = ocr_results[0] if ocr_results else None

        if recognized_text == practice_syllabus:
            recognized_texts = "완벽 => " + recognized_text
            passed_ocr = True
        else:
            # 3) 후보군 기반 자모 일치 여부 재확인
            ocr_results = ocr_reader.readtext(img_bytes, detail=0, decoder="greedy_best2")
            recognized_text = ocr_results[0] if ocr_results else ""

            eval_count = 2 if has_jongseung(practice_syllabus) else 2
            if eval_count <= count_jamo_matches(recognized_text, practice_syllabus):
                recognized_texts = "괜찮음(후보군) => " + extract_letters(recognized_text)
                passed_ocr = True
            else:
                recognized_texts = "인식실패 => " + recognized_text

        # 4) 4단계 손글씨 정량 평가 함수 호출
        score_result = evaluate_character(
            passed_ocr,
            images,
            stroke_counts,
            stroke_points,
            practice_syllabus,
            user_type,
        )

        results.append(
            {
                "cell_index": int(cell_id),
                "original_text": practice_syllabus,
                "score": score_result["score"],
                "stage": score_result["stage"],
                "feedback": score_result["reason"],
                "recognized_text": recognized_texts,
                "stage2_debug_state": score_result.get("stage2_debug_state", None),
                "stage3_debug_state": score_result.get("stage3_debug_state", None),
                "stage4_debug_state": score_result.get("stage4_debug_state", None),
            }
        )

        # 5) 단계별 실패 글자 요약 누적
        stage_string = score_result["stage"]
        for idx, result_code in enumerate(stage_string):
            if result_code == "1":
                summary[idx] += practice_syllabus

    avg_score = sum(r["score"] for r in results) / len(results) if results else 0.0
    final_feedbacks = [r["feedback"] for r in results]
    return avg_score, summary, final_feedbacks, results


async def _decode_and_evaluate(
    cells: Dict[str, Tuple[str, List[int]]],
    payload: EvaluationRequestBase,
) -> ResultResponse:
    """
    Base64 PNG 획 이미지를 검증·디코딩하고 스레드풀 + 세마포어 환경에서 OCR·점수를 산출합니다.
    정규 미션 채점(/evaluate)과 AI/자유 연습 채점(/evaluate/free)이 동일 로직을 재사용합니다.
    """
    # Base64 PNG 이미지 검증·디코딩 (포맷·크기·해상도 제한 포함)
    decoded_cells = {}
    for cell_id in cells:
        encoded = payload.cell_images[cell_id]
        try:
            images = decode_base64_image_list(encoded)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if len(images) != len(encoded) or len({image.size for image in images}) != 1:
            raise HTTPException(status_code=422, detail="획 이미지를 읽을 수 없습니다.")
        decoded_cells[cell_id] = images

    # 스레드풀 + 세마포어로 OCR/평가 격리 실행 (타 API 이벤트 루프 응답성 유지)
    async with _evaluation_semaphore:
        avg_score, summary, final_feedbacks, results = await run_in_threadpool(
            _run_ocr_and_scoring,
            cells,
            decoded_cells,
            payload,
        )

    return ResultResponse(
        avg_score=avg_score,
        summary=summary,
        feedback=final_feedbacks,
        results=results,
    )


@router.post("/evaluate", response_model=ResultResponse)
async def evaluate_handwriting(
    payload: ResultCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    인증된 사용자 본인의 손글씨 제출을 검증·채점하고 단일 트랜잭션으로 학습 기록을 저장합니다.
    """
    # 1) 인증된 사용자 본인의 채점 제출인지 소유권 검증 (타인 user_id 대리 제출 차단)
    verify_user_ownership(current_user, payload.user_id)

    if get_user_by_id(db=db, user_id=current_user.user_id) is None:
        raise HTTPException(status_code=404, detail="User not found")

    step = db.get(Step, payload.step_id)
    if step is None:
        raise HTTPException(status_code=404, detail="Step not found")

    try:
        cells = validate_submission(payload, step.step_text)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    # 2) 이미지 검증·디코딩 및 스레드풀 OCR·채점 수행
    response = await _decode_and_evaluate(cells, payload)

    # 3) 채점 결과(MissionRecord + Result + submission_time + isCleared) 단일 트랜잭션 저장
    try:
        save_evaluation_outcome(
            db=db,
            user_id=current_user.user_id,
            step_id=payload.step_id,
            avg_score=response.avg_score,
            passing_score=PASSING_SCORE,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail="평가 결과 저장 중 오류가 발생했습니다.") from exc

    return response


@router.post("/evaluate/free", response_model=ResultResponse)
async def evaluate_free_handwriting(
    payload: ResultFreeCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    AI 생성 텍스트 등 자유 연습 손글씨를 검증·채점합니다.
    정규 커리큘럼(Step) 일치 검사 및 MissionRecord/Result DB 저장 없이 채점 결과만 반환합니다.
    """
    # 1) 인증된 사용자 본인의 채점 제출인지 소유권 검증
    verify_user_ownership(current_user, payload.user_id)

    if get_user_by_id(db=db, user_id=current_user.user_id) is None:
        raise HTTPException(status_code=404, detail="User not found")

    try:
        cells = validate_free_submission(payload)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    # 2) 공용 파이프라인으로 이미지 디코딩·OCR·점수 산출
    return await _decode_and_evaluate(cells, payload)
