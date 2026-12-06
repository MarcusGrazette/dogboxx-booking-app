#!/usr/bin/env bash
# Nightly Postgres backup → R2, run by the db-backup Railway cron service.
#
# Reaches Postgres over Railway's private network (DATABASE_URL is the
# internal URL), so it needs no public database connection.
#
# Retention is the bucket's, not this script's: a lifecycle rule deletes dumps
# 31 days after upload and a 30-day bucket lock blocks deleting or overwriting
# them before then. Hence timestamped names — a second run on the same day
# can't overwrite the first.
#
# Required variables: DATABASE_URL, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY,
# R2_ENDPOINT_URL. Optional: SENTRY_DSN — reports each run to the Sentry Cron
# monitor `db-backup` (in_progress, then ok or error), so Sentry alerts on a
# failed run and on a run that never starts. The in_progress check-in carries
# MONITOR_CONFIG, which creates the monitor or updates it to match: the monitor
# is defined here, not in the Sentry dashboard.
set -euo pipefail

BUCKET="${BACKUP_BUCKET:-dogboxx-db-backups}"
MIN_SIZE=10240

# Keep the schedule in step with db-backup's cronSchedule in .railway/railway.ts.
MONITOR_SLUG="db-backup"
MONITOR_CONFIG='{"schedule": {"type": "crontab", "value": "0 2 * * *"},
  "timezone": "UTC", "checkin_margin": 15, "max_runtime": 15,
  "failure_issue_threshold": 1, "recovery_threshold": 1}'

# Check-in URL from the DSN (https://<key>@<host>/<project_id>):
# https://<host>/api/<project_id>/cron/<slug>/<key>/
CRON_URL=""
if [ -n "${SENTRY_DSN:-}" ]; then
    if [[ "$SENTRY_DSN" =~ ^(https?)://([^@/]+)@([^/]+)/([0-9]+)/?$ ]]; then
        CRON_URL="${BASH_REMATCH[1]}://${BASH_REMATCH[3]}/api/${BASH_REMATCH[4]}/cron/${MONITOR_SLUG}/${BASH_REMATCH[2]}/"
    else
        echo "warning: SENTRY_DSN not in the expected form; skipping Sentry check-ins" >&2
    fi
fi
# Pairs this run's in_progress check-in with its ok/error.
CHECK_IN_ID="$(cat /proc/sys/kernel/random/uuid)"

checkin() {
    # Best-effort: a Sentry outage must never fail the backup itself.
    [ -n "$CRON_URL" ] || return 0
    if [ "$1" = in_progress ]; then
        curl -fsS -m 10 -o /dev/null -X POST "${CRON_URL}?check_in_id=${CHECK_IN_ID}" \
            -H 'Content-Type: application/json' \
            --data "{\"check_in_id\": \"${CHECK_IN_ID}\", \"status\": \"in_progress\", \"monitor_config\": ${MONITOR_CONFIG}}" \
            || echo "warning: Sentry check-in ($1) failed" >&2
    else
        curl -fsS -m 10 -o /dev/null "${CRON_URL}?check_in_id=${CHECK_IN_ID}&status=$1" \
            || echo "warning: Sentry check-in ($1) failed" >&2
    fi
}

fail() {
    echo "error: $1" >&2
    checkin error
    exit 1
}

# Any unexpected failure (set -e) still reports the run as failed.
trap 'checkin error' ERR

checkin in_progress

for var in DATABASE_URL R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY R2_ENDPOINT_URL; do
    [ -n "${!var:-}" ] || fail "$var is not set"
done

# The private network can take a moment to come up after the container starts.
for _ in $(seq 1 30); do
    pg_isready -q -d "$DATABASE_URL" && break
    sleep 1
done
pg_isready -q -d "$DATABASE_URL" || fail "Postgres not reachable after 30s"

FILE="$(date -u +%Y-%m-%dT%H%M%SZ).sql.gz"
WORKDIR="$(mktemp -d)"
trap 'checkin error; cd /; rm -rf "${WORKDIR:?}"' ERR
cd "$WORKDIR"

pg_dump "$DATABASE_URL" --clean --if-exists | gzip > "$FILE"

# A real dump of this schema is far over 10 KB even on a near-empty database.
# Below that, something failed silently — never upload it.
SIZE=$(stat -c%s "$FILE")
[ "$SIZE" -ge "$MIN_SIZE" ] \
    || fail "dump is only $SIZE bytes (expected at least $MIN_SIZE); not uploading"

AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" \
    aws s3 cp "$FILE" "s3://${BUCKET}/${FILE}" --endpoint-url "$R2_ENDPOINT_URL" --no-progress

cd /
rm -rf "${WORKDIR:?}"
trap - ERR
echo "Backup complete: ${FILE} (${SIZE} bytes)"
checkin ok
