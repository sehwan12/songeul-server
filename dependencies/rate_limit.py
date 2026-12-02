"""
슬라이딩 윈도우 기반 인메모리 요청 제한(Rate Limit) 공용 유틸리티 모듈.

외부 유료 API(Gemini 등) 과금 폭증 방지 및 남용(DoS) 차단을 위해
여러 엔드포인트에서 동일한 인터페이스로 호출량을 제어할 수 있도록 제공합니다.
"""

from collections import deque
from threading import Lock
from typing import Deque, Dict
import math
import time

from fastapi import HTTPException, status

# 키별 최근 요청 타임스탬프(monotonic 초)를 저장하는 스레드 안전 저장소
_rate_limit_lock = Lock()
_request_timestamps: Dict[str, Deque[float]] = {}


def enforce_rate_limit(key: str, limit: int, window_seconds: int) -> None:
    """
    지정된 키(key)에 대해 window_seconds 동안 최대 limit회까지만 요청을 허용합니다.
    한도를 초과하면 Retry-After 헤더와 함께 429 Too Many Requests 예외를 발생시킵니다.
    """
    if limit <= 0 or window_seconds <= 0:
        raise ValueError("limit과 window_seconds는 1 이상의 양수여야 합니다.")

    now = time.monotonic()
    cutoff = now - window_seconds

    with _rate_limit_lock:
        timestamps = _request_timestamps.get(key)
        if timestamps is None:
            timestamps = deque()
            _request_timestamps[key] = timestamps

        # 윈도우 범위를 벗어난 과거 요청 기록 제거
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()

        if len(timestamps) >= limit:
            retry_after = max(1, math.ceil(window_seconds - (now - timestamps[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="요청 횟수 제한을 초과했습니다. 잠시 후 다시 시도해주세요.",
                headers={"Retry-After": str(retry_after)},
            )

        timestamps.append(now)


def reset_rate_limits() -> None:
    """
    저장된 모든 요청 제한 기록을 초기화합니다. (자동화 테스트 격리용 편의 함수)
    """
    with _rate_limit_lock:
        _request_timestamps.clear()
