# syntax=docker/dockerfile:1
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

FROM python:3.13-slim
# OCR (Tesseract, English) and PDF page rendering (Poppler) for scanned documents and images (v0.10)
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng poppler-utils \
 && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --no-create-home app \
 && mkdir -p /app/data/storage && chown -R app:app /app/data
WORKDIR /app
COPY --from=build --chown=app:app /app /app
# Uploaded originals live here; mount a volume on it (docker-compose: ai-storage).
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 RAGZ_STORAGE_DIR=/app/data/storage
VOLUME ["/app/data/storage"]
USER app
EXPOSE 8001
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/health/live').status==200 else 1)"
CMD ["uvicorn", "ai_engine.main:app", "--host", "0.0.0.0", "--port", "8001", "--no-server-header"]
