FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

LABEL org.opencontainers.image.title="Atlas Ansible Runtime" \
      org.opencontainers.image.source="https://github.com/benchristian88/atlas" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
        'libzstd1=1.5.7+dfsg-1+deb13u1' 'login.defs=1:4.17.4-2+deb13u1' 'passwd=1:4.17.4-2+deb13u1' \
    && rm -rf /var/lib/apt/lists/*
COPY vendor/sdk /vendor/sdk
RUN pip install --no-index --no-deps --require-hashes --find-links /vendor/sdk -r /vendor/sdk/requirements.txt
COPY apps/runtime/ansible/requirements.lock .
RUN pip install --no-cache-dir --no-deps -r requirements.lock && pip check \
    && useradd --system --uid 10001 atlas-runtime
COPY apps/runtime/ansible/atlas_runtime ./atlas_runtime
COPY apps/runtime/ansible/baseline.json apps/runtime/ansible/sbom.cdx.json apps/runtime/ansible/collections.lock.json ./
COPY apps/runtime/ansible/notices ./notices
COPY vendor/collections /vendor/collections
RUN python -m atlas_runtime.collections /vendor/collections
ENV ANSIBLE_COLLECTIONS_PATH=/app/collections ANSIBLE_COLLECTIONS_SCAN_SYS_PATH=False
USER atlas-runtime
CMD ["python", "-m", "atlas_runtime.server"]
