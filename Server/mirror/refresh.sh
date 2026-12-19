#!/bin/bash
# Refreshes the mirror database from the real one every REFRESH_INTERVAL_SEC (default 10 minutes).
# The real database is only READ (pg_dump). A failed refresh leaves the previous copy untouched.
set -u
export PGPASSWORD="$POSTGRES_PASSWORD"
SRC="${SOURCE_DATABASE_URL/postgresql+psycopg/postgresql}"
LOCAL=(-h postgres -U "$POSTGRES_USER")
INTERVAL="${REFRESH_INTERVAL_SEC:-600}"

log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }
write_status() { printf '%s' "$1" > /mirror/status.json.tmp && mv /mirror/status.json.tmp /mirror/status.json; }

refresh() {
  set -o pipefail
  rm -f /tmp/src.dump
  pg_dump "$SRC" -Fc -Z 3 --no-owner --no-privileges -f /tmp/src.dump || return 1
  psql "${LOCAL[@]}" -d postgres -v ON_ERROR_STOP=1 -q -c "DROP DATABASE IF EXISTS esp_new" -c "CREATE DATABASE esp_new" || return 1
  # The provider's PostgreSQL adds "ALTER COLUMN ... SET (pg_attver=...)": an ordinary PostgreSQL refuses it.
  pg_restore --no-owner --no-privileges -f - /tmp/src.dump | grep -v 'SET (pg_attver=' \
    | psql "${LOCAL[@]}" -d esp_new -v ON_ERROR_STOP=1 -q || return 1
  tables=$(psql "${LOCAL[@]}" -d esp_new -t -A -c "select count(*) from information_schema.tables where table_schema='public'") || return 1
  users=$(psql "${LOCAL[@]}" -d esp_new -t -A -c "select count(*) from users") || return 1
  if [ "${tables:-0}" -lt 40 ] || [ "${users:-0}" -lt 1 ]; then log "check failed: tables=$tables users=$users"; return 1; fi
  # swap in a few milliseconds: nobody may connect between the rename and the end
  psql "${LOCAL[@]}" -d postgres -v ON_ERROR_STOP=1 -q <<SQL || return 1
ALTER DATABASE esp ALLOW_CONNECTIONS false;
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('esp','esp_new') AND pid <> pg_backend_pid();
ALTER DATABASE esp RENAME TO esp_old;
ALTER DATABASE esp_new RENAME TO esp;
DROP DATABASE esp_old;
SQL
  rm -f /tmp/src.dump
  TABLES="$tables"
  return 0
}

log "refresher started, interval ${INTERVAL}s"
while true; do
  started=$(date +%s)
  TABLES=0
  if refresh; then
    seconds=$(( $(date +%s) - started ))
    write_status "{\"refreshed_at\": \"$(date -u '+%Y-%m-%dT%H:%M:%S+00:00')\", \"seconds\": $seconds, \"tables\": $TABLES, \"error\": null}"
    log "refresh ok: ${seconds}s, ${TABLES} tables"
  else
    log "refresh FAILED (the previous copy stays)"
    prev=$(cat /mirror/status.json 2>/dev/null || echo '{}')
    printf '%s' "$prev" | grep -q refreshed_at || prev='{}'
    echo "$(date -u '+%Y-%m-%d %H:%M:%S') last refresh failed" > /mirror/last_error.txt
  fi
  elapsed=$(( $(date +%s) - started ))
  wait=$(( INTERVAL - elapsed )); [ "$wait" -lt 30 ] && wait=30
  sleep "$wait"
done
