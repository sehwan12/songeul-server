"""
구조화(JSON) 보안 감사 로그 공용 유틸리티 모듈.

인증 실패(401), 권한 거부/IDOR 시도(403), 호출량 제한 초과(429), 처리되지 않은 서버 예외(500)를
토큰·비밀번호·개인정보를 제외하고 일관된 JSON 형식으로 기록하여 사고 탐지 및 사후 추적을 지원합니다.
"""

from datetime import datetime, timezone
import json
import logging
from typing import Optional

from fastapi import Request

# 전용 보안 감사 로거 (로그 수집기/SIEM 필터링 용이)
audit_logger = logging.getLogger("songeul.security.audit")
if not audit_logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    audit_logger.addHandler(_handler)
audit_logger.setLevel(logging.INFO)


def _extract_client_ip(request: Optional[Request]) -> str:
    """요청 객체에서 클라이언트 IP를 안전하게 추출합니다."""
    if request is None:
        return ""
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return ""


def log_security_event(
    event: str,
    *,
    status_code: int,
    request: Optional[Request] = None,
    user_id: Optional[int] = None,
    error_type: Optional[str] = None,
    reason: Optional[str] = None,
) -> None:
    """
    보안 감사 이벤트를 JSON 문자열로 구조화해 기록합니다.
    민감정보(JWT, 비밀번호, 이메일 원문 등)는 절대 인자로 전달하지 않습니다.
    """
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "status_code": status_code,
        "method": request.method if request else "",
        "path": request.url.path if request else "",
        "client_ip": _extract_client_ip(request),
    }
    if user_id is not None:
        payload["user_id"] = user_id
    if error_type:
        payload["error_type"] = error_type
    if reason:
        payload["reason"] = reason

    serialized = json.dumps(payload, ensure_ascii=False)
    if status_code >= 500:
        audit_logger.error(serialized)
    else:
        audit_logger.warning(serialized)
