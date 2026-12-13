#!/bin/bash
# Runs once, when the MySQL data volume is first created. Least-privilege users:
# the ingest code may read, insert and update (SOS status); Grafana may only read.
set -euo pipefail
mysql -uroot -p"${MYSQL_ROOT_PASSWORD}" <<SQL
CREATE USER 'ingest'@'%' IDENTIFIED BY '${INGEST_DB_PASSWORD}';
GRANT SELECT, INSERT, UPDATE ON \`${MYSQL_DATABASE}\`.* TO 'ingest'@'%';
CREATE USER 'grafana_ro'@'%' IDENTIFIED BY '${GRAFANA_DB_PASSWORD}';
GRANT SELECT ON \`${MYSQL_DATABASE}\`.* TO 'grafana_ro'@'%';
SQL
