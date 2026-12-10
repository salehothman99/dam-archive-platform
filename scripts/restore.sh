#!/usr/bin/env sh
# Restore a backup produced by the platform:  scripts/restore.sh path/to/archive-backup-YYYYMMDD-HHMMSS.tar.gz
# WARNING: replaces the current database and stored files.
set -e
[ -f "$1" ] || { echo "usage: $0 <backup.tar.gz>"; exit 1; }
cd "$(dirname "$0")/.."
TMP=$(mktemp -d)
tar -xzf "$1" -C "$TMP"
[ -f "$TMP/database.sql" ] || { echo "backup has no database.sql (PostgreSQL dump)"; exit 1; }
printf "This will REPLACE the current archive with %s. Type YES to continue: " "$1"
read ans; [ "$ans" = "YES" ] || { echo "aborted"; exit 1; }
docker compose stop web worker
docker compose exec -T db psql -U archive -d archive -v ON_ERROR_STOP=1 < "$TMP/database.sql"
docker compose run --rm --no-deps -v "$TMP/storage:/restore:ro" --entrypoint sh web \
  -c 'rm -rf /data/storage/* && cp -a /restore/. /data/storage/'
docker compose start web worker
rm -rf "$TMP"
echo "restore complete"
