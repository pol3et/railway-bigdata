FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_NO_CACHE=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr=5.3.0-2 tesseract-ocr-eng=1:4.1.0-2 \
    tesseract-ocr-deu=1:4.1.0-2 tesseract-ocr-hun=1:4.1.0-2 \
    libgl1=1.6.0-1 libglib2.0-0=2.74.6-2+deb12u9 && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir uv==0.13.8
COPY pyproject.toml uv.lock README.md ./
# Keep the heavy CPU dependency layer reusable across source-only integrations.
RUN uv sync --frozen --no-dev --no-editable --extra documents --no-install-project
COPY src ./src
COPY labelling ./labelling
COPY infra/containers ./infra/containers
RUN uv sync --frozen --no-dev --no-editable --extra documents
# Fail the build if a dependency ever reintroduces GPU runtime packages.
RUN .venv/bin/python -c "import importlib.metadata as m, torch; assert torch.version.cuda is None; assert not [d.metadata['Name'] for d in m.distributions() if d.metadata['Name'].lower().startswith(('nvidia-', 'cuda-', 'triton'))]"
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH="/app/src:/app"
# Named context is the pre-provisioned external cache; never download model weights.
COPY --from=model_assets . /opt/rail-models/
RUN python infra/containers/platform_ops.py assets /opt/rail-models \
    && tesseract --list-langs | grep -x eng \
    && tesseract --list-langs | grep -x deu \
    && tesseract --list-langs | grep -x hun
ENV RAIL_MODEL_CACHE_ROOT=/opt/rail-models DOCLING_ARTIFACTS_PATH=/opt/rail-models/docling \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 RAIL_OCR_LANGUAGES=hun+deu+eng
CMD ["python", "-m", "railway_engine", "component", "jobs", "worker", "--lane", "doc", "--queue", "documents"]
