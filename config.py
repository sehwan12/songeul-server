"""
애플리케이션 보안·운영 환경 설정 중앙 검증 모듈.

JWT 비밀키 강도(32자 이상), 허용 알고리즘(HS256), 토큰 만료 범위(5~120분),
정적 프로필 저장 경로, 공개 베이스 URL, 환경별 CORS 출처 목록을 일관되게 관리합니다.
"""

import os
from typing import List

from dotenv import load_dotenv

# .env 파일 로드 (이미 설정된 프로세스 환경 변수는 덮어쓰지 않음)
load_dotenv()

# JWT 보안 정책 상수
MIN_JWT_SECRET_LENGTH = 32
ALLOWED_JWT_ALGORITHMS = {"HS256"}
DEFAULT_JWT_ALGORITHM = "HS256"
MIN_ACCESS_TOKEN_EXPIRE_MINUTES = 5
MAX_ACCESS_TOKEN_EXPIRE_MINUTES = 120
DEFAULT_ACCESS_TOKEN_EXPIRE_MINUTES = 60

# 프로필 이미지 기본 저장 경로 (auth / userController 공통 통일)
DEFAULT_STATIC_PROFILE_DIR = "/app/static/profile"

# 비운영(개발) 환경에서 CORS_ORIGINS 미설정 시 사용할 기본 로컬 화이트리스트
DEFAULT_DEV_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://10.0.2.2:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]


def get_app_env() -> str:
    """현재 실행 환경(APP_ENV)을 소문자로 반환합니다. 기본값은 'development'입니다."""
    return os.getenv("APP_ENV", "development").strip().lower() or "development"


def is_production_env() -> bool:
    """운영 환경(APP_ENV=production) 여부를 반환합니다."""
    return get_app_env() == "production"


def get_jwt_secret_key() -> str:
    """
    JWT 서명 비밀키를 조회하고 최소 길이(32자)를 검증합니다.
    비밀키가 누락되었거나 32자 미만이면 ValueError를 발생시켜 취약한 키 사용을 차단합니다.
    """
    secret_key = os.getenv("JWT_SECRET_KEY", "").strip()
    if len(secret_key) < MIN_JWT_SECRET_LENGTH:
        raise ValueError(
            f"JWT_SECRET_KEY는 최소 {MIN_JWT_SECRET_LENGTH}자 이상으로 설정해야 합니다."
        )
    return secret_key


def get_jwt_algorithm() -> str:
    """
    JWT 서명 알고리즘을 조회하고 허용된 알고리즘(HS256)인지 검증합니다.
    """
    algorithm = os.getenv("JWT_ALGORITHM", DEFAULT_JWT_ALGORITHM).strip() or DEFAULT_JWT_ALGORITHM
    if algorithm not in ALLOWED_JWT_ALGORITHMS:
        raise ValueError(
            f"허용되지 않은 JWT_ALGORITHM('{algorithm}')입니다. 허용 값: {sorted(ALLOWED_JWT_ALGORITHMS)}"
        )
    return algorithm


def get_access_token_expire_minutes() -> int:
    """
    JWT 액세스 토큰 만료 시간(분)을 조회하고 허용 범위(5~120분)를 검증합니다.
    """
    raw_value = os.getenv(
        "JWT_ACCESS_EXPIRE_MINUTES", str(DEFAULT_ACCESS_TOKEN_EXPIRE_MINUTES)
    ).strip()
    try:
        minutes = int(raw_value)
    except ValueError as exc:
        raise ValueError("JWT_ACCESS_EXPIRE_MINUTES는 정수여야 합니다.") from exc

    if not (MIN_ACCESS_TOKEN_EXPIRE_MINUTES <= minutes <= MAX_ACCESS_TOKEN_EXPIRE_MINUTES):
        raise ValueError(
            f"JWT_ACCESS_EXPIRE_MINUTES는 {MIN_ACCESS_TOKEN_EXPIRE_MINUTES}~"
            f"{MAX_ACCESS_TOKEN_EXPIRE_MINUTES} 범위여야 합니다."
        )
    return minutes


def get_static_profile_dir() -> str:
    """프로필 이미지 저장 디렉토리 경로를 단일 설정으로 반환합니다."""
    return os.getenv("STATIC_PROFILE_DIR", DEFAULT_STATIC_PROFILE_DIR).strip() or DEFAULT_STATIC_PROFILE_DIR


def get_public_base_url() -> str:
    """
    서버가 신뢰하는 공개 베이스 URL(예: https://api.example.com)을 반환합니다.
    설정되지 않은 경우 빈 문자열을 반환하며, 요청 Host 헤더는 절대 신뢰하지 않습니다.
    """
    return os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")


def get_cors_origins() -> List[str]:
    """
    CORS 허용 출처(Origin) 화이트리스트를 반환합니다.
    와일드카드('*')는 보안상 무시하며, 운영 환경에서 미설정 시 빈 목록을 반환합니다.
    """
    raw_origins = os.getenv("CORS_ORIGINS", "").strip()
    if raw_origins:
        return [
            origin.strip().rstrip("/")
            for origin in raw_origins.split(",")
            if origin.strip() and origin.strip() != "*"
        ]
    if is_production_env():
        return []
    return list(DEFAULT_DEV_CORS_ORIGINS)


def validate_startup_config() -> None:
    """
    서버 기동 시 필수 보안 설정(JWT 비밀키 강도·알고리즘·만료 시간)을 검증합니다.
    잘못된 설정이 감지되면 즉시 예외를 발생시켜 안전하지 않은 서버 기동을 거부합니다.
    """
    get_jwt_secret_key()
    get_jwt_algorithm()
    get_access_token_expire_minutes()
