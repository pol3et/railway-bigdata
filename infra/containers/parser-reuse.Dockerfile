# Test-only reuse of the operator's explicitly pinned local environment image.
# The launcher tags the inspected immutable image ID and checks that binding.
ARG PARSER_BASE_IMAGE
FROM ${PARSER_BASE_IMAGE} AS retained_environment
FROM retained_environment
WORKDIR /app
ARG PARSER_TEST_OCR=0
RUN if [ "$PARSER_TEST_OCR" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr=5.3.0-2 tesseract-ocr-hun=1:4.1.0-2 \
    tesseract-ocr-deu=1:4.1.0-2 tesseract-ocr-eng=1:4.1.0-2 fonts-dejavu-core=2.37-6 \
    && rm -rf /var/lib/apt/lists/*; fi
# Remove the previous source snapshot inside this disposable build image; keep
# its frozen Python environment. No host path or volume is mounted here.
RUN python -c "from pathlib import Path; import shutil; root=Path('/app'); assert root.resolve()==Path('/app'); [(shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()) for p in root.iterdir() if p.name!='.venv']"
COPY . .
COPY --from=retained_environment /app/tests/engine/C/.tools /app/tests/engine/C/.tools
# Offline by default; an explicit build argument permits missing frozen packages.
# Both paths preserve the lockfile and perform no package-version upgrades.
ARG PARSER_SYNC_OFFLINE=1
RUN if [ "$PARSER_SYNC_OFFLINE" = "1" ]; then uv sync --offline --frozen --extra documents --group dev; \
    else uv sync --frozen --extra documents --group dev; fi
CMD ["python", "scripts/parser_checks.py"]
