#!/usr/bin/env sh
# Create a full backup (database + files) inside the backups volume and copy it to ./backups-host
set -e
cd "$(dirname "$0")/.."
NAME=$(docker compose exec -T web flask backup | tail -1)
mkdir -p backups-host
docker compose cp "web:$NAME" ./backups-host/
echo "backup saved to ./backups-host/$(basename "$NAME")"
