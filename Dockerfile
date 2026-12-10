FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    STORAGE_DIR=/data/storage BACKUP_DIR=/data/backups FLASK_APP=app:create_app

RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng poppler-utils postgresql-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts
RUN useradd --system --create-home --uid 1000 archive && mkdir -p /data/storage /data/backups /srv/instance \
    && chown -R archive /data /srv/instance
USER archive

EXPOSE 8000
CMD ["sh", "-c", "flask init-db && exec gunicorn -w ${WEB_WORKERS:-4} -b 0.0.0.0:8000 --timeout 300 --access-logfile - 'app:create_app()'"]
