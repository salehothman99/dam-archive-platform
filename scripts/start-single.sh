#!/bin/sh
# Single-container start for free hosts (Render free, Koyeb free...):
# web + background worker in one container, database on Supabase, files on Supabase Storage.
set -e
flask init-db
flask storage-setup
flask ensure-admin
if [ "${SEED_DEMO:-0}" = "1" ]; then
    flask seed-demo   # does nothing if data already exists
fi
if [ "${RUN_WORKER:-1}" = "1" ]; then
    python -m app.worker &
fi
exec gunicorn -w "${WEB_WORKERS:-1}" --threads "${WEB_THREADS:-4}" -b "0.0.0.0:${PORT:-8000}" \
    --timeout 300 --access-logfile - 'app:create_app()'
