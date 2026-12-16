#!/usr/bin/env bash
# Runs every migration chain of both portals into the two-schema database (order and commands as in deploy/db/README.md).
# Needs a Python environment with alembic and the services' dependencies (the repo's .venv works). Never prints URLs.
#
#   STUDENT_MIG_URL=postgresql+psycopg://student_mig:...@HOST:PORT/DB \
#   INSTITUTE_MIG_URL=postgresql+psycopg://institute_mig:...@HOST:PORT/DB \
#   INSTITUTE_APP_URL=postgresql+psycopg://institute_app:...@HOST:PORT/DB \
#     deploy/db/migrate_two_schemas.sh
set -euo pipefail
: "${STUDENT_MIG_URL:?}" "${INSTITUTE_MIG_URL:?}" "${INSTITUTE_APP_URL:?}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1 PATH="$ROOT/.venv/bin:$PATH"
export REDIS_URL=redis://unused CORS_ORIGINS=http://unused SESSION_COOKIE_SECURE=false FRONTEND_RESET_URL=http://unused/reset-password

up() {   # up <service dir> <description>   (environment: the variables for this run)
  (cd "$1" && alembic upgrade head >/dev/null 2>&1) && echo "ok    $2" || { echo "FAILED $2 (rerun it by hand to see the error)"; exit 1; }
}
for s in authentication enrollment test attempt result notification; do
  PYTHONPATH=. DB_SCHEMA=student DATABASE_URL="$STUDENT_MIG_URL" up "$ROOT/student-backend/student-$s-service" "student-$s"
done
# The Institute schema holds the Student enrollment tables too (providers, branches, batches, enrollments); the migration needs a students table first.
if [ "$(psql "${INSTITUTE_MIG_URL/+psycopg/}" -tAc "select to_regclass('institute.students') is not null")" != "t" ]; then
  echo "institute.students is missing: run deploy/db/bootstrap_two_schemas.sql first" >&2; exit 1
fi
PYTHONPATH=. DB_SCHEMA=institute DATABASE_URL="$INSTITUTE_MIG_URL" up "$ROOT/student-backend/student-enrollment-service" "student-enrollment tables in schema institute"
for s in identity organization academics enrollment paper exam operations; do
  PYTHONPATH=".:$ROOT/institute-backend/institute-common" DB_SCHEMA=institute DATABASE_URL="$INSTITUTE_APP_URL" MIGRATION_DATABASE_URL="$INSTITUTE_MIG_URL" \
    up "$ROOT/institute-backend/institute-$s-service" "institute-$s"
done
echo "all chains applied"
