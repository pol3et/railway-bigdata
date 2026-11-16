ARG DOCUMENT_IMAGE=b-jobs-start-document:inputs-ba0a2f2693616499222ac7d0231a94ea6abb234653fa8840d2704d0941084d1c
FROM ${DOCUMENT_IMAGE}
# Reuse the CPU reader/model layer; only test tools are added here.
RUN uv pip install --python /app/.venv/bin/python --no-cache pytest==9.0.1 playwright==1.65.2
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && /app/.venv/bin/python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH=/workspace/src:/workspace
WORKDIR /workspace
