#!/bin/bash
# Runs on the EcoLink host from `ecolink-update` (first boot and every later update). Idempotent.
# Persistent state lives on the data volume under /data; /opt/ecolink/app is replaced each time.
set -euo pipefail
export AWS_DEFAULT_REGION="$(cat /opt/ecolink/region)"

app=/opt/ecolink/app
state=/data/ecolink
mkdir -p "$state" /data/mysql /data/grafana
chown 472:0 /data/grafana                     # Grafana's container user

# The ingest database password is shared with the ingest Lambda, so it comes from Secrets
# Manager. The other passwords are generated here once and never leave this server.
if [ ! -s "$state/ecolink.env" ]; then
  ingest_password="$(aws secretsmanager get-secret-value --secret-id ecolink/ingest-db \
    --query SecretString --output text)"
  (umask 077 && cat > "$state/ecolink.env" <<ENV
MYSQL_ROOT_PASSWORD=$(openssl rand -hex 24)
INGEST_DB_PASSWORD=$ingest_password
GRAFANA_DB_PASSWORD=$(openssl rand -hex 24)
GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 12)
ECOLINK_MYSQL_BIND=0.0.0.0
ECOLINK_MYSQL_DATA=/data/mysql
ECOLINK_GRAFANA_DATA=/data/grafana
ENV
  )
fi
cp "$state/ecolink.env" "$app/.env"

cd "$app"
docker compose up -d --remove-orphans
docker compose ps
