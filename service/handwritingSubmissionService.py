from math import isfinite
from typing import TYPE_CHECKING

from aiModel.utils.stroke_utils import (
    CHOSUNG_LIST,
    JUNGSUNG_LIST,
    STROKE_DIRECTION_RULES,
    decompose_hangul,
)

if TYPE_CHECKING:
    from dto.resultDTO import ResultCreate


STANDALONE_JAMO = set(CHOSUNG_LIST + JUNGSUNG_LIST)
# These compound jamo have a stroke count in the app but no direction rule yet.
COMPOUND_STROKE_COUNTS = {"ㅙ": 5, "ㄼ": 7}


def _stroke_count(jamo: str) -> int:
    return COMPOUND_STROKE_COUNTS.get(jamo, len(STROKE_DIRECTION_RULES.get(jamo, {})))


def _writable_cells(text: str) -> dict[str, tuple[str, list[int]]]:
    """
    연습 문장에서 필기 가능한 한글/단독 자모 셀과 자모별 기대 획수([초성, 중성, 종성])를 계산합니다.
    Flutter 클라이언트의 calculateDetailedStrokeCounts 규격 및 UTF-16 오프셋과 일치해야 합니다.
    """
    cells = {}
    cell = 0
    for character in text:
        jamo = decompose_hangul(character)
        if isinstance(jamo, tuple):
            cells[str(cell)] = (character, [_stroke_count(part) for part in jamo])
        elif character in CHOSUNG_LIST:
            # 단독 자음은 초성 위치([획수, 0, 0])로 전달됩니다.
            cells[str(cell)] = (character, [_stroke_count(character), 0, 0])
        elif character in JUNGSUNG_LIST:
            # 단독 모음은 Flutter 클라이언트 규격과 동일하게 중성 위치([0, 획수, 0])로 전달됩니다.
            cells[str(cell)] = (character, [0, _stroke_count(character), 0])
        # Flutter 그리드는 UTF-16 코드 유닛 오프셋을 셀 인덱스로 사용합니다.
        cell += 2 if ord(character) > 0xFFFF else 1
    return cells


def _validate_cells_and_strokes(
    payload: "ResultCreate",
    cells: dict[str, tuple[str, list[int]]],
) -> dict[str, tuple[str, list[int]]]:
    """
    제출된 셀 이미지, 자모별 세부 획수, 시작/끝 획 좌표가 기대 셀 구조와 일치하는지 검증합니다.
    미션 채점과 AI/자유 연습 채점이 동일한 검증 로직을 재사용합니다.
    """
    if not cells or payload.cell_images.keys() != cells.keys():
        raise ValueError("필기해야 하는 모든 칸을 완성해 주세요.")
    if payload.firstandlast_stroke.keys() != cells.keys():
        raise ValueError("제출한 이미지와 획 좌표의 칸이 일치하지 않습니다.")

    for cell, (_, expected_counts) in cells.items():
        if payload.detailed_strokecounts.get(cell) != expected_counts:
            raise ValueError(f"{int(cell) + 1}번째 칸의 자모별 획수가 올바르지 않습니다.")
        stroke_count = sum(expected_counts)
        points = payload.firstandlast_stroke[cell]
        if len(payload.cell_images[cell]) != stroke_count or len(points) != stroke_count * 2:
            raise ValueError(f"{int(cell) + 1}번째 칸의 이미지와 획 좌표 수가 올바르지 않습니다.")
        if not all(isfinite(point.x) and isfinite(point.y) for point in points):
            raise ValueError(f"{int(cell) + 1}번째 칸의 획 좌표가 올바르지 않습니다.")

    return cells


def validate_submission(
    payload: "ResultCreate", step_text: str
) -> dict[str, tuple[str, list[int]]]:
    """정규 미션 제출 시 DB의 step_text 일치 여부와 필기 셀/획수를 검증합니다."""
    if payload.practice_text != step_text:
        raise ValueError("연습 문장이 미션과 일치하지 않습니다.")

    cells = _writable_cells(step_text)
    return _validate_cells_and_strokes(payload, cells)


def validate_free_submission(
    payload: "ResultCreate",
) -> dict[str, tuple[str, list[int]]]:
    """AI 생성 텍스트 등 자유 연습 제출 시 practice_text 기준으로 필기 셀/획수를 검증합니다."""
    text = (payload.practice_text or "").strip()
    if not text:
        raise ValueError("연습 문장이 비어 있습니다.")
    cells = _writable_cells(text)
    return _validate_cells_and_strokes(payload, cells)
