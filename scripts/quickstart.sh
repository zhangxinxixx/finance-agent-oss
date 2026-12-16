#!/usr/bin/env bash
# Serve the compiled workbench and API together, using a checkout-local PostgreSQL cluster.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

for tool in uv node pnpm pg_config; do
  command -v "$tool" >/dev/null || { echo "Missing prerequisite: $tool" >&2; exit 1; }
done
pg_bin=$(pg_config --bindir)
[[ -x "$pg_bin/initdb" ]] || { echo "Install the PostgreSQL server, including initdb." >&2; exit 1; }
if (( EUID == 0 )); then
  echo "Run as a regular user. PostgreSQL cannot start as root." >&2
  exit 1
fi

state="$PWD/.quickstart"
pgdata="$state/postgres"
port=${PORT:-8765}
uv sync --locked --inexact
pnpm --dir apps/frontend-web install --frozen-lockfile
pnpm --dir apps/frontend-web build

mkdir -p "$state/home" "$state/storage"
if [[ ! -f "$pgdata/PG_VERSION" ]]; then
  "$pg_bin/initdb" -D "$pgdata" --encoding=UTF8 --locale=C --auth-local=peer --auth-host=reject
fi
# A short, private socket path also works when the checkout has spaces in its name.
socket=$(mktemp -d /tmp/finance-agent.XXXXXXXX)
cleanup() {
  if [[ -n "${api_pid:-}" ]]; then
    kill -TERM "$api_pid" 2>/dev/null || true
    wait "$api_pid" || true
  fi
  if [[ -n "${started:-}" ]]; then
    "$pg_bin/pg_ctl" -D "$pgdata" -m fast -w stop
  fi
  rmdir "$socket"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$pg_bin/pg_ctl" -D "$pgdata" -l "$state/postgres.log" -o "-h '' -k $socket -p 5432" -w start
started=1

echo "Finance Agent  http://127.0.0.1:$port/dashboard  (Ctrl+C to stop)"
env -i PATH="$PATH" HOME="$state/home" LANG=C.UTF-8 no_proxy=127.0.0.1,localhost,::1 \
  DATABASE_URL="postgresql:///postgres?host=$socket&port=5432" \
  FINANCE_AGENT_STORAGE_ROOT="$state/storage" FINANCE_AGENT_QUICKSTART=1 \
  PYTHON_DOTENV_DISABLED=1 FINANCE_AGENT_DISABLE_BACKGROUND_JOBS=1 DAGSTER_GRAPHQL_URL="" \
  .venv/bin/python -m uvicorn apps.api.main:app --host 127.0.0.1 --port "$port" &
api_pid=$!
wait "$api_pid"
