#!/usr/bin/env bash
# Exercise both migration and restart on a disposable checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ ! -e .quickstart ]] || { echo "Use a clean checkout for this check." >&2; exit 1; }
export PORT=${PORT:-18765}
base="http://127.0.0.1:$PORT"
log=$(mktemp)
stop_app() {
  if [[ -n "${pid:-}" ]] && kill -0 "$pid" 2>/dev/null; then
    kill -TERM "$pid"
    wait "$pid" || [[ $? == 143 ]]
  fi
  pid=
}
trap 'stop_app; cat "$log" >&2; rm -f "$log"' EXIT
for run in initial restart; do
  ./scripts/quickstart.sh > "$log" 2>&1 &
  pid=$!
  for _ in {1..480}; do
    kill -0 "$pid"
    if curl -fs --max-time 2 "$base/ready" >/dev/null; then break; fi
    sleep 1
  done
  curl -fsS "$base/ready" | grep -q '"database":"ready"'
  curl -fsS "$base/dashboard" | grep -q 'id="root"'
  curl -fsS "$base/fonts/ibm-plex-sans/IBMPlexSans-Regular.woff2" -o /dev/null
  curl -fsS "$base/api/data-status/summary" -o /dev/null
  curl -fsS "$base/api/scheduler/activity" | .venv/bin/python -c '
import json, sys
activity = json.load(sys.stdin)
assert not activity["items"], activity
assert [s["source"] for s in activity["sources"] if s["status"] == "ok"] == ["database"], activity
'
  stop_app
  [[ -f .quickstart/postgres/PG_VERSION && ! -f .quickstart/postgres/postmaster.pid ]]
  echo "$run passed"
done
trap - EXIT
rm -f "$log"
