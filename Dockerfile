# Python 3.11 슬림 이미지를 사용하여 pillow>=13.0.0 보안 패치 및 지원 런타임을 확보합니다.
FROM python:3.11-slim

# 최소 권한 실행을 위한 비루트 시스템 사용자/그룹 생성
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser

# 컨테이너 작업 디렉토리 설정
WORKDIR /app

# 의존성 파일 먼저 복사 후 설치 (레이어 캐시 활용)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 애플리케이션 소스 복사 및 소유권 부여 (.dockerignore로 민감 파일 제외)
COPY --chown=appuser:appgroup . .

# 실행 권한 및 쓰기 필요 디렉토리(프로필 정적 파일, EasyOCR 캐시) 소유권 보장
RUN chmod +x entrypoint.sh \
    && mkdir -p /app/static/profile /app/.easyocr_cache \
    && chown -R appuser:appgroup /app/static /app/.easyocr_cache

# 비루트 사용자로 전환
USER appuser

# 앱 실행 포트 노출
EXPOSE 8000

# 컨테이너 상태 점검용 Liveness 헬스체크
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live')"

# 컨테이너 시작 시 마이그레이션 후 서버 실행
ENTRYPOINT ["./entrypoint.sh"]

CMD ["gunicorn", "main:app", \
     "-k", "uvicorn.workers.UvicornWorker", \
     "-w", "1", \
     "-b", "0.0.0.0:8000", \
     "--preload"]
