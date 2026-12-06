FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATABASE_PATH=/data/freeze-bot.sqlite3 \
    HEALTH_HOST=0.0.0.0 \
    HEALTH_PORT=8080

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ".[nostr]"

RUN useradd --create-home --uid 10001 freeze \
    && mkdir -p /data \
    && chown -R freeze:freeze /app /data
USER freeze
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import os,sys,urllib.request; p=os.environ.get('HEALTH_PORT','8080'); r=urllib.request.urlopen(f'http://127.0.0.1:{p}/readyz', timeout=4); sys.exit(0 if r.status == 200 else 1)"

ENTRYPOINT ["freeze-bot"]
