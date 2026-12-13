FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_NO_CACHE=1
WORKDIR /app
ARG RAIL_PYPI_INDEX_URL=https://pypi.org/simple
COPY infra/containers/uv-bootstrap.txt /tmp/uv-bootstrap.txt
RUN python -m pip install --no-cache-dir --require-hashes --index-url "$RAIL_PYPI_INDEX_URL" -r /tmp/uv-bootstrap.txt
COPY pyproject.toml uv.lock ./
# Keep the existing lightweight document readers, excluding optional neural engines.
RUN uv export --frozen --extra documents --no-dev --no-emit-project \
        --prune torch --prune torchvision --prune docling --prune sentence-transformers --output-file /tmp/locked.txt \
    && uv venv /app/.venv \
    && uv pip sync --python /app/.venv/bin/python --require-hashes --index-url "$RAIL_PYPI_INDEX_URL" /tmp/locked.txt \
    && rm /tmp/locked.txt
COPY README.md ./
COPY src ./src
COPY labelling ./labelling
COPY infra/containers ./infra/containers
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH="/app/src:/app" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
ENTRYPOINT []
CMD ["python", "-m", "railway_engine", "--help"]
