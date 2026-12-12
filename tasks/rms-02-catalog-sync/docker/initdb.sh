#!/bin/bash
# Create the local role `rms` and the development database `rms_dev`, loaded from the dev seed.
# PostgreSQL must be running (services.sh start).
set -euo pipefail
cd /tmp

SEED=${1:-/opt/rms/devdata/seed.sql}
[ -f "$SEED" ] || { echo "initdb: seed not found: $SEED" >&2; exit 1; }

as_postgres() { runuser -u postgres -- psql -X -q -v ON_ERROR_STOP=1 "$@"; }

as_postgres -c "DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rms') THEN
    CREATE ROLE rms LOGIN CREATEDB PASSWORD 'rms';
  END IF;
END \$\$;"
as_postgres -c "DROP DATABASE IF EXISTS rms_dev"
as_postgres -c "CREATE DATABASE rms_dev OWNER rms"

PGPASSWORD=rms psql -X -q -v ON_ERROR_STOP=1 -h localhost -U rms -d rms_dev -f "$SEED"
echo "initdb: rms_dev loaded from $SEED"
