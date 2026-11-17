ARG RAIL_FOUND_BASE_IMAGE
FROM ${RAIL_FOUND_BASE_IMAGE}
WORKDIR /app
COPY src ./src
COPY contracts ./contracts
COPY config ./config
COPY tests ./tests
COPY db ./db
COPY infra ./infra
COPY pyproject.toml ./pyproject.toml
ENV PYTHONPATH=/app/src:/app:/test-deps PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
ENTRYPOINT []
CMD ["python", "-m", "tests.engine.AP.foundation", "--help"]
