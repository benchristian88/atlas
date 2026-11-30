FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

LABEL org.opencontainers.image.title="Atlas Impact" \
      org.opencontainers.image.source="https://github.com/benchristian88/atlas" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        'libzstd1=1.5.7+dfsg-1+deb13u1' 'login.defs=1:4.17.4-2+deb13u1' 'passwd=1:4.17.4-2+deb13u1' \
    && rm -rf /var/lib/apt/lists/*

COPY vendor/sdk /vendor/sdk
RUN pip install --no-index --no-deps --require-hashes --find-links /vendor/sdk -r /vendor/sdk/requirements.txt
COPY apps/api/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --require-hashes -r requirements.txt && pip check
COPY apps/api/app ./app
COPY apps/worker/worker ./worker
COPY apps/runtime/ansible/baseline.json apps/runtime/ansible/requirements.lock ./runtime-baseline/
RUN useradd --system --uid 10001 atlas
USER atlas

CMD ["python", "-m", "worker.main"]
