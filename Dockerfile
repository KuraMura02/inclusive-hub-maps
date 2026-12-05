# syntax=docker/dockerfile:1
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Private photo storage (re-encoded, EXIF-stripped JPEGs); not served publicly.
RUN mkdir -p /app/storage/uploads /app/data && chown -R app:app /app/storage /app/data
# No VOLUME instruction: on Railway a volume is attached in the service settings.

USER app

# the default SQLite file must be somewhere the app user can write; set DATABASE_URL for PostgreSQL
ENV DATABASE_URL=sqlite:////app/data/inclusive_hub.db

ENV PORT=8000
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+__import__('os').environ.get('PORT','8000')+'/api/health', timeout=4).status==200 else 1)"

# Railway sets $PORT. Default to 8000.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
