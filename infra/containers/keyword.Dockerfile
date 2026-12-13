FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_NO_CACHE=1
WORKDIR /app
RUN python -m pip install --no-cache-dir uv==0.13.8
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY labelling ./labelling
COPY infra/containers ./infra/containers
RUN uv sync --frozen --no-dev --no-editable \
    && uv export --frozen --extra documents --no-dev --no-emit-project --no-hashes > /tmp/locked.txt \
    && uv pip install --python /app/.venv/bin/python --constraints /tmp/locked.txt pdfplumber lingua-language-detector fonttools \
    && rm /tmp/locked.txt
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH="/app/src:/app" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
ENTRYPOINT []
CMD ["python", "-m", "railway_engine", "--help"]
