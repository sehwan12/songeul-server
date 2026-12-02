"""
AI 모델 가중치 파일 무결성(SHA-256) 검증 유틸리티 모듈.

런타임 중 변조되거나 외부에서 오염된 PyTorch 가중치(.pth) 로드를 차단하기 위해
EasyOCR 초기화 전 사전 고정된 SHA-256 해시와 파일 내용을 대조합니다.
"""

import hashlib
import hmac
from pathlib import Path
from typing import Mapping

# 배포에 포함되는 고정 EasyOCR 모델 가중치의 기준 SHA-256 해시
EXPECTED_EASYOCR_MODEL_SHA256: Mapping[str, str] = {
    "craft_mlt_25k.pth": "4a5efbfb48b4081100544e75e1e2b57f8de3d84f213004b14b85fd4b3748db17",
    "korean_g2.pth": "ecdead53c909748aad74bc2f2beeab3e3ad751134db6335e97ea19f879ca407e",
}

_HASH_CHUNK_BYTES = 1024 * 1024  # 1MB 단위 스트리밍 해시 계산


def calculate_sha256(file_path: str | Path) -> str:
    """파일 내용을 1MB 청크 단위로 읽어 소문자 SHA-256 16진수 해시를 계산합니다."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"모델 가중치 파일을 찾을 수 없습니다: {path}")

    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def verify_model_sha256(file_path: str | Path, expected_sha256: str) -> None:
    """
    단일 모델 가중치 파일의 SHA-256 해시가 기대값과 일치하는지 상수 시간 비교로 검증합니다.
    일치하지 않으면 ValueError를 발생시켜 안전하지 않은 모델 로딩을 거부합니다.
    """
    actual_sha256 = calculate_sha256(file_path)
    if not hmac.compare_digest(actual_sha256.lower(), expected_sha256.strip().lower()):
        raise ValueError(
            f"모델 파일 무결성 검증 실패 ({Path(file_path).name}): SHA-256 체크섬이 일치하지 않습니다."
        )


def verify_easyocr_model_cache(
    model_dir: str | Path,
    expected_hashes: Mapping[str, str] = EXPECTED_EASYOCR_MODEL_SHA256,
) -> None:
    """
    EasyOCR 캐시 디렉토리 내 필수 가중치 파일 전체의 존재 여부와 SHA-256 무결성을 검증합니다.
    """
    base_dir = Path(model_dir)
    for filename, expected_sha256 in expected_hashes.items():
        verify_model_sha256(base_dir / filename, expected_sha256)
