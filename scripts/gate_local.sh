#!/bin/sh
# The four CI gates plus the production build, run on this computer, with one
# report at the end. For when GitHub Actions cannot run (its free minutes ran
# out on 19 Nov 2026), and before any push, so CI minutes are not spent finding
# out what a local run would have said.
#
#   make gate-local                       # everything
#   GATE_STEPS="check db" make gate-local  # some of it
#   GATE_BASE=origin/main                  # gitleaks scans GATE_BASE..HEAD
#
# Steps, as CI runs them: check (make check), db (make test-db, failing on any
# skip), e2e (the hermetic Playwright suite), security (gitleaks + make audit),
# build (the web production build, which CI does not run).
#
# The database is a throwaway Postgres 17 cluster this script creates in
# .gate-local/pgdata on its own port and deletes afterwards. It never connects
# to your own Postgres or to any database that existed before it started.
#
# Writes .gate-local/<step>.log and .gate-local/REPORT.md. Exits 1 if a step fails.
set -u

REPO=$(cd "$(dirname "$0")/.." && pwd)
cd "$REPO"
OUT="$REPO/.gate-local"
STEPS=${GATE_STEPS:-check db e2e security build}
BASE=${GATE_BASE:-origin/main}
PGPORT_GATE=${GATE_PG_PORT:-55499}

# Fixed, offline settings, the same as CI's.
export USD_INR_SOURCE=fixed_config USD_INR_FIXED_RATE=90 NEXT_TELEMETRY_DISABLED=1
export PLAYWRIGHT_PORT=${PLAYWRIGHT_PORT:-3399} PLAYWRIGHT_API_PORT=${PLAYWRIGHT_API_PORT:-8399} \
  PLAYWRIGHT_MAIL_PORT=${PLAYWRIGHT_MAIL_PORT:-2599}

find_pg() {
  for d in "${PG_BIN:-}" "$(dirname "$(command -v initdb 2>/dev/null || echo /x/x)")" \
           "/c/Program Files/PostgreSQL/17/bin" /usr/lib/postgresql/17/bin; do
    [ -n "$d" ] && [ -x "$d/initdb" -o -x "$d/initdb.exe" ] && { printf '%s\n' "$d"; return; }
  done
}

rm -rf "$OUT"; mkdir -p "$OUT"
SHA=$(git rev-parse --short HEAD)
DIRTY=$(git status --porcelain | grep -vc '^??' || true)
STARTED=$(date '+%Y-%m-%d %H:%M %Z')
RESULTS=""
FAILED=0
PG_UP=0

pg_start() {
  [ "$PG_UP" = 1 ] && return 0
  PGB=$(find_pg); [ -n "$PGB" ] || { echo "no Postgres 17 binaries (set PG_BIN)"; return 1; }
  "$PGB/initdb" -D "$OUT/pgdata" -U postgres -A trust -E UTF8 >"$OUT/pg-init.log" 2>&1 || return 1
  "$PGB/pg_ctl" -D "$OUT/pgdata" -o "-p $PGPORT_GATE -c listen_addresses=127.0.0.1" -l "$OUT/pg.log" -w start >/dev/null || return 1
  PG_UP=1
}
pg_stop() {
  [ "$PG_UP" = 1 ] && "$PGB/pg_ctl" -D "$OUT/pgdata" -m fast -w stop >/dev/null 2>&1
  PG_UP=0; rm -rf "$OUT/pgdata"
}
trap pg_stop EXIT INT TERM

# A fresh database with the six login roles and every migration.
fresh_db() {
  db=$1
  "$PGB/psql" -X -q -h 127.0.0.1 -p "$PGPORT_GATE" -U postgres -d postgres -c "create database $db" || return 1
  "$PGB/psql" -X -q -h 127.0.0.1 -p "$PGPORT_GATE" -U postgres -d "$db" -v ON_ERROR_STOP=1 -f db/init/00_roles.sql >/dev/null || return 1
  DATABASE_URL_MIGRATOR="postgresql://fortitude_migrator:dev_migrator_pw@127.0.0.1:$PGPORT_GATE/$db" make migrate
}

summary() { # the last pytest / playwright / vitest count line in a log
  grep -aE '([0-9]+ (passed|failed|skipped))|Tests +[0-9]+' "$1" | tail -1 | sed 's/=//g; s/^ *//' | cut -c1-120
}

run_step() {
  name=$1; log="$OUT/$name.log"; t0=$(date +%s)
  printf '== %s ... ' "$name"
  case "$name" in
    check) make check >"$log" 2>&1 ;;
    db)
      { pg_start && fresh_db fortitude_gate_db &&
        TEST_DATABASE_URL="postgresql://postgres@127.0.0.1:$PGPORT_GATE/fortitude_gate_db" TEST_DATABASE_IS_THROWAWAY=1 make test-db
      } >"$log" 2>&1 && ! grep -qE '[0-9]+ skipped' "$log" ;;
    e2e)
      { pg_start && fresh_db fortitude_gate_e2e &&
        u="127.0.0.1:$PGPORT_GATE/fortitude_gate_e2e" &&
        DATABASE_URL_APP="postgresql://fortitude_app:dev_app_pw@$u" \
        DATABASE_URL_ADMIN="postgresql://fortitude_admin:dev_admin_pw@$u" \
        DATABASE_URL_SYSTEM="postgresql://fortitude_system:dev_system_pw@$u" \
        DATABASE_URL_MIGRATOR="postgresql://fortitude_migrator:dev_migrator_pw@$u" \
        OTP_PEPPER=dev-pepper-at-least-32-bytes-base64 FORTITUDE_E2E_VENUE=fixture pnpm e2e
      } >"$log" 2>&1 ;;
    security)
      { command -v gitleaks >/dev/null || { echo "gitleaks is not installed"; false; } } &&
      { gitleaks git . --config .gitleaks.toml --redact --no-banner --log-opts="$BASE..HEAD" && make audit; } >"$log" 2>&1 ;;
    build) pnpm --filter @fortitude/web build >"$log" 2>&1 ;;
    *) echo "unknown step $name" >"$log"; false ;;
  esac
  rc=$?; secs=$(( $(date +%s) - t0 ))
  if [ $rc -eq 0 ]; then verdict=PASS; else verdict=FAIL; FAILED=1; fi
  echo "$verdict (${secs}s)"
  RESULTS="$RESULTS| $name | $verdict | $(summary "$log") | ${secs}s |
"
}

for s in $STEPS; do run_step "$s"; done
pg_stop

{
  echo "# Local gate report"
  echo
  echo "- Commit: \`$SHA\`$( [ "$DIRTY" != 0 ] && echo " plus $DIRTY uncommitted change(s): this report does not describe a commit" )"
  echo "- Started: $STARTED; secrets scanned on \`$BASE..HEAD\`"
  echo "- Overall: $( [ $FAILED = 0 ] && echo '**PASS**' || echo '**FAIL**' )"
  echo
  echo "| Step | Result | Last count line | Time |"
  echo "| --- | --- | --- | --- |"
  printf '%s' "$RESULTS"
  echo
  echo "Logs: \`.gate-local/<step>.log\`."
} >"$OUT/REPORT.md"
cat "$OUT/REPORT.md"
exit $FAILED
