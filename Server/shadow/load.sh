#!/bin/bash
# Loads a fresh copy of the cloud database into the shadow database "esp" (the cloud database is only READ).
# The shadow backend must be stopped (Install-Shadow / Reset-Shadow do that). Anything written in the shadow is lost.
set -eu
export PGPASSWORD="$POSTGRES_PASSWORD"
SRC="${SOURCE_DATABASE_URL/postgresql+psycopg/postgresql}"
LOCAL=(-h postgres -U "$POSTGRES_USER")
set -o pipefail
echo "dumping the cloud database ..."
pg_dump "$SRC" -Fc -Z 3 --no-owner --no-privileges -f /tmp/src.dump
psql "${LOCAL[@]}" -d postgres -v ON_ERROR_STOP=1 -q <<SQL
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'esp' AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS esp;
CREATE DATABASE esp;
SQL
echo "loading into the shadow database ..."
# The provider's PostgreSQL adds "ALTER COLUMN ... SET (pg_attver=...)": an ordinary PostgreSQL refuses it.
pg_restore --no-owner --no-privileges -f - /tmp/src.dump | grep -v 'SET (pg_attver=' \
  | psql "${LOCAL[@]}" -d esp -v ON_ERROR_STOP=1 -q
tables=$(psql "${LOCAL[@]}" -d esp -t -A -c "select count(*) from information_schema.tables where table_schema='public'")
users=$(psql "${LOCAL[@]}" -d esp -t -A -c "select count(*) from users")
rm -f /tmp/src.dump
if [ "${tables:-0}" -lt 40 ] || [ "${users:-0}" -lt 1 ]; then echo "CHECK FAILED: tables=$tables users=$users"; exit 1; fi
echo "loaded: $tables tables, $users users"
