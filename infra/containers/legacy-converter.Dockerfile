# Operator provisioning only. Default target is the converter, not the test controls.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70 AS converter
ARG LIBREOFFICE_VERSION=4:7.4.7-1+deb12u14
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer-nogui=${LIBREOFFICE_VERSION} \
    libreoffice-calc-nogui=${LIBREOFFICE_VERSION} \
    libreoffice-impress-nogui=${LIBREOFFICE_VERSION} \
    && rm -rf /var/lib/apt/lists/*
COPY src/railway_engine/documents/legacy/in_container.py /opt/rail-legacy/in_container.py
USER 65532:65532
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/work LANG=C.UTF-8
ENTRYPOINT ["python", "/opt/rail-legacy/in_container.py"]

# Authoring capability is isolated from the converter's runtime image.
FROM converter AS fixture-author
COPY infra/containers/legacy_controls/author_fixture.py /opt/rail-legacy/author_fixture.py
ENTRYPOINT ["python", "/opt/rail-legacy/author_fixture.py"]

# Deliberately permissive macro positive control exists in this test image only.
FROM converter AS qualification
COPY infra/containers/legacy_controls/probe.py /opt/rail-legacy/probe.py
COPY infra/containers/legacy_controls/macro_fixture.py /opt/rail-legacy/macro_fixture.py
ENTRYPOINT ["python", "/opt/rail-legacy/probe.py"]

# A build without --target still produces the production converter.
FROM converter AS runtime
