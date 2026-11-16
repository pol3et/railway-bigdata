ARG RAIL_SS_IMAGE=eng-int-runtime:local
FROM railway-engine-web:local AS webtools
FROM ${RAIL_SS_IMAGE}
RUN uv pip install --python /app/.venv/bin/python --no-cache pytest==9.0.1
COPY --from=webtools /usr/local/bin/node /usr/local/bin/node
COPY --from=webtools /app/node_modules/typescript /opt/typescript
RUN ln -s /opt/typescript/bin/tsc /usr/local/bin/tsc
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src:/app
WORKDIR /app
