"""
AI 한글 손글씨 평가 백엔드 FastAPI 애플리케이션 진입점.

- 서버 기동(lifespan) 시 필수 보안 설정(JWT 비밀키 32자 이상, HS256 등)을 사전 검증합니다.
- 운영 환경(APP_ENV=production)에서는 /docs, /redoc, /openapi.json 노출을 차단합니다.
- CORS는 와일드카드('*') 및 allow_credentials=True 조합을 제거하고 화이트리스트만 허용합니다.
- 전역 예외 핸들러와 HTTP 보안 이벤트(401/403/429) 구조화 감사 로그를 일괄 적용합니다.
- 컨테이너 헬스체크용 경량 엔드포인트(/health/live)를 제공합니다.
"""

from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
import uvicorn

from config import get_cors_origins, is_production_env, validate_startup_config
import controller.auth as auth
import controller.evaluation as evaluate
import controller.get_fromDB as loadData
import controller.text_generator as text_generator
import controller.userController as loadUser
from dependencies.audit_logger import log_security_event

# 구조화 보안 감사 로그를 남길 HTTP 상태코드 -> 이벤트명 매핑
_AUDIT_EVENT_BY_STATUS = {
    401: "auth_failure",
    403: "forbidden_access",
    429: "rate_limit_exceeded",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """서버 기동 시 필수 보안 설정을 검증합니다. 설정 오류 시 서버 기동을 거부합니다."""
    validate_startup_config()
    yield


def create_app() -> FastAPI:
    """
    환경 변수(APP_ENV, CORS_ORIGINS 등)를 반영해 FastAPI 애플리케이션 인스턴스를 생성합니다.
    테스트 환경에서도 개발/운영 설정을 격리 검증할 수 있도록 팩토리 패턴을 사용합니다.
    """
    is_prod = is_production_env()
    application = FastAPI(
        title="AI-HandWriting-Evaluation",
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
    )

    # HTTP 보안 이벤트(401/403/429) 자동 감사 로깅 및 표준 JSON 응답
    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        event_name = _AUDIT_EVENT_BY_STATUS.get(exc.status_code)
        if event_name:
            log_security_event(
                event_name,
                status_code=exc.status_code,
                request=request,
                reason=str(exc.detail) if exc.detail else None,
            )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers,
        )

    # 처리되지 않은 모든 예외를 포착해 내부 스택트레이스 노출 없이 500 JSON 반환 및 감사 로그 기록
    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        log_security_event(
            "unhandled_error",
            status_code=500,
            request=request,
            error_type=type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    # 도메인별 라우터 등록
    application.include_router(evaluate.router, prefix="/api/step", tags=["Evaluation"])
    application.include_router(auth.router, prefix="/api/auth", tags=["Auth"])
    application.include_router(loadData.router, prefix="/api/data", tags=["Data"])
    application.include_router(loadUser.router, prefix="/api/user", tags=["User"])
    application.include_router(text_generator.router, prefix="/api/text", tags=["TextGenerator"])

    # 환경별 화이트리스트 CORS 적용 (Bearer 토큰 인증 방식이므로 allow_credentials=False)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=get_cors_origins(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    # 정적 파일 디렉토리가 없으면 생성 후 마운트
    os.makedirs("static", exist_ok=True)
    application.mount("/static", StaticFiles(directory="static"), name="static")

    @application.get("/health/live", tags=["Health"])
    async def health_live():
        """컨테이너 및 로드밸런서 Liveness 헬스체크 엔드포인트."""
        return {"status": "ok"}

    return application


# 로컬 실행 방법:
# docker-compose up -d db
# uvicorn main:app --reload --port 8000
app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
