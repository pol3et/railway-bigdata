# Test-only Linux environment; base images are the repository's existing pins.
FROM node:24.22.0-bookworm-slim@sha256:91acba91b842bec0bf7ea6f5e09c644c7ccad72c4996ed9616d861d1c7cd60d4 AS typescript
RUN npm install --prefix /tools --no-save --ignore-scripts --no-audit --no-fund typescript@5.9.3

FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
WORKDIR /app
ARG PARSER_TEST_OCR=0
RUN if [ "$PARSER_TEST_OCR" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr=5.3.0-2 tesseract-ocr-hun=1:4.1.0-2 \
    tesseract-ocr-deu=1:4.1.0-2 tesseract-ocr-eng=1:4.1.0-2 fonts-dejavu-core=2.37-6 \
    && rm -rf /var/lib/apt/lists/*; fi
ENV UV_CONCURRENT_BUILDS=1 UV_CONCURRENT_INSTALLS=1 UV_CONCURRENT_DOWNLOADS=2
RUN python -m pip install --no-cache-dir uv==0.13.8
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project --extra documents --group dev
COPY src ./src
COPY labelling ./labelling
RUN uv sync --frozen --extra documents --group dev
COPY . .
COPY --from=typescript /usr/local/bin/node /usr/local/bin/node
COPY --from=typescript /tools/node_modules/typescript /app/tests/engine/C/.tools/node_modules/typescript
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH="/app/src:/app" \
    PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
    RAIL_TEST_DATABASE_URL="postgresql://postgres@db:5432/postgres"
CMD ["python", "scripts/parser_checks.py"]
