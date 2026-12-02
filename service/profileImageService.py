"""
프로필 이미지 안전 업로드 공용 서비스 모듈.

회원가입(controller/auth.py)과 프로필 사진 변경(controller/userController.py)이
동일한 보안 검증·재인코딩·저장 경로 정책을 재사용하도록 단일화합니다.

적용 보안 통제:
1. 64KB 청크 스트리밍 읽기로 5MB 초과 페이로드를 메모리 선로딩 전에 즉시 413 차단
2. 클라이언트 Content-Type/확장자 신뢰 금지 — Pillow 실제 이미지 파싱(JPEG/PNG/WEBP) 검증
3. 해상도 상한(2048x2048) 검사 및 RGB 변환·썸네일(512x512)·JPEG 재인코딩으로 EXIF 및 악성 폴리글랏 제거
4. 요청 Host / X-Forwarded-Host 헤더 신뢰 전면 제거 (PUBLIC_BASE_URL 또는 상대경로만 반환)
"""

from io import BytesIO
import os
import re
from typing import Optional
from uuid import uuid4

from fastapi import HTTPException, UploadFile, status
from PIL import Image, UnidentifiedImageError

from config import get_public_base_url, get_static_profile_dir

# 프로필 업로드 보안 제한 상수
MAX_PROFILE_IMAGE_BYTES = 5 * 1024 * 1024  # 5MB
STREAM_CHUNK_BYTES = 64 * 1024             # 64KB 청크 단위 읽기
MAX_PROFILE_IMAGE_DIMENSION = 2048         # 입력 이미지 가로·세로 최대 해상도
TARGET_THUMBNAIL_SIZE = (512, 512)         # 저장 시 최대 리사이즈 크기
ALLOWED_IMAGE_FORMATS = ["JPEG", "PNG", "WEBP"]

# 파일명 접두어에 허용할 안전한 문자 패턴 (경로 역참조 방지)
_SAFE_OWNER_KEY_RE = re.compile(r"[^a-zA-Z0-9_-]")


def _sanitize_owner_key(owner_key: str) -> str:
    """파일명에 포함될 소유자 식별자에서 경로 구분자 등 비허용 문자를 제거합니다."""
    cleaned = _SAFE_OWNER_KEY_RE.sub("_", str(owner_key or "user")).strip("_")
    return (cleaned or "user")[:64]


def _convert_to_safe_rgb(image: Image.Image) -> Image.Image:
    """
    투명 채널(RGBA/LA/P)이 있는 이미지를 흰색 배경에 합성하여 안전하게 RGB로 변환합니다.
    """
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return image.convert("RGB")


async def save_validated_profile_image(
    file: UploadFile,
    owner_key: str,
    upload_dir: Optional[str] = None,
    public_base_url: Optional[str] = None,
) -> str:
    """
    업로드된 프로필 이미지를 스트리밍 검증·재인코딩 후 디스크에 저장하고 안전한 URL을 반환합니다.

    Args:
        file: FastAPI UploadFile 객체
        owner_key: 파일명 접두어로 사용할 사용자 식별자 (user_id 또는 firebase_uid)
        upload_dir: 저장 디렉토리 오버라이드 (미지정 시 config.get_static_profile_dir 사용)
        public_base_url: 공개 베이스 URL 오버라이드 (미지정 시 config.get_public_base_url 사용)

    Returns:
        저장된 프로필 이미지의 공개 URL 또는 '/static/profile/<파일명>' 상대경로
    """
    # 1) 스트리밍 청크 읽기로 메모리 고갈 전에 5MB 초과 즉시 차단
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await file.read(STREAM_CHUNK_BYTES)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_PROFILE_IMAGE_BYTES:
            raise HTTPException(
                status_code=getattr(status, "HTTP_413_CONTENT_TOO_LARGE", 413),
                detail="File too large",
            )
        chunks.append(chunk)

    if total_bytes == 0:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Invalid image content",
        )

    raw_bytes = b"".join(chunks)

    # 2) Pillow로 실제 이미지 매직바이트·포맷·해상도 검증 및 안전한 JPEG 재인코딩
    # Decompression Bomb 방지를 위해 입력 픽셀 상한을 명시적으로 확인
    max_pixels = MAX_PROFILE_IMAGE_DIMENSION * MAX_PROFILE_IMAGE_DIMENSION
    previous_max_pixels = Image.MAX_IMAGE_PIXELS
    try:
        Image.MAX_IMAGE_PIXELS = max(max_pixels, previous_max_pixels or max_pixels)
        with Image.open(BytesIO(raw_bytes), formats=ALLOWED_IMAGE_FORMATS) as img:
            if (
                img.width > MAX_PROFILE_IMAGE_DIMENSION
                or img.height > MAX_PROFILE_IMAGE_DIMENSION
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Image dimensions too large",
                )
            rgb_image = _convert_to_safe_rgb(img)
            rgb_image.thumbnail(TARGET_THUMBNAIL_SIZE)

            # 재인코딩된 안전한 바이트 생성 (EXIF 메타데이터 및 폴리글랏 페이로드 제거)
            encoded_buf = BytesIO()
            rgb_image.save(encoded_buf, format="JPEG", quality=85, optimize=True)
            safe_jpeg_bytes = encoded_buf.getvalue()
    except HTTPException:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Invalid image content",
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_max_pixels

    # 3) 단일 통일 저장 경로에 안전 파일명으로 기록
    target_dir = upload_dir or get_static_profile_dir()
    os.makedirs(target_dir, exist_ok=True)

    safe_owner = _sanitize_owner_key(owner_key)
    filename = f"{safe_owner}_{uuid4().hex}.jpg"
    filepath = os.path.join(target_dir, filename)
    with open(filepath, "wb") as output_file:
        output_file.write(safe_jpeg_bytes)

    # 4) 요청 Host / X-Forwarded-Host 헤더는 절대 신뢰하지 않고 고정 PUBLIC_BASE_URL 또는 상대경로 반환
    url_path = f"/static/profile/{filename}"
    resolved_base_url = (
        public_base_url.strip().rstrip("/")
        if public_base_url is not None
        else get_public_base_url()
    )
    if resolved_base_url:
        return f"{resolved_base_url}{url_path}"
    return url_path
