# syntax=docker/dockerfile:1
# Verified Python 3.12 Bookworm manifest; update deliberately with dependency checks.
FROM python:3.12-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /opt/knowly
RUN --mount=type=secret,id=proxy_ca \
    set -eu; \
    if [ -f /run/secrets/proxy_ca ]; then \
      printf 'Acquire::https::CaInfo "/run/secrets/proxy_ca";\n' > /etc/apt/apt.conf.d/99-build-ca; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates ffmpeg espeak-ng poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus tesseract-ocr-kaz; \
    rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/99-build-ca
COPY requirements.txt ./
COPY deploy/constraints.txt ./deploy/constraints.txt
RUN --mount=type=secret,id=proxy_ca \
    set -eu; \
    if [ -f /run/secrets/proxy_ca ]; then export PIP_CERT=/run/secrets/proxy_ca; fi; \
    python -m pip install --requirement requirements.txt --constraint deploy/constraints.txt
RUN groupadd --gid 10001 knowly && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin knowly
COPY --chown=10001:10001 app ./app
COPY --chown=10001:10001 supabase/migrations ./supabase/migrations
COPY --chown=10001:10001 deploy/preflight.py ./deploy/preflight.py
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["python", "-c", "import http.client; c=http.client.HTTPConnection('127.0.0.1',8000,timeout=3); c.request('GET','/ready'); assert c.getresponse().status==200"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]

