ARG RAIL_EVPUB_IMAGE=b-doc-quality-runner:local
FROM ${RAIL_EVPUB_IMAGE}
RUN uv pip install --no-cache --python /opt/quality/.venv/bin/python pytest==9.0.1
WORKDIR /workspace
ENV PYTHONPATH=/workspace/src:/workspace PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "pytest", "tests/engine/EP", "db/tests/EP"]
