FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    STATE_DIR=/data \
    PORT=8099

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# A interface é estática e vai junto do pacote, sem etapa de build.
COPY app/ ./app/

VOLUME ["/data"]
EXPOSE 8099

HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8099')+'/api/state',timeout=4)" || exit 1

# O entrypoint é o próprio CLI: `docker compose run --rm immich2youtube detect`, etc.
ENTRYPOINT ["/usr/bin/tini", "--", "python", "-m", "app"]
CMD ["serve"]
