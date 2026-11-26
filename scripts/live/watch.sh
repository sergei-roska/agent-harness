#!/usr/bin/env bash
# Heartbeat watcher for live Product runs. Exits on the first of:
#   - any state change of the exact target Task (full task_id, parsed as JSON)
#   - any change of the owner generation/state/recovery flag, or the owner process exiting
#   - HEARTBEAT seconds elapsed (default 600), even when nothing changed
# Usage: watch.sh TASK_ID [OWNER_PID] [HEARTBEAT_SECONDS]
# Environment: ROOT, RUNTIME_ID, BINDING (as for api.py), PROJECT_ID (default project from BINDING),
#              WATCH_INTERVAL seconds between reads (default 60; reads contend with the owner),
#              WATCH_LOG (default $ROOT/../watch.log)
set -u
TASK_ID=$1
OWNER_PID=${2:-}
HEARTBEAT=${3:-600}
INTERVAL=${WATCH_INTERVAL:-60}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
: "${ROOT:?}" "${RUNTIME_ID:?}" "${BINDING:?}"
PROJECT_ID=${PROJECT_ID:-${BINDING%%:*}}
LOG=${WATCH_LOG:-$(dirname "$ROOT")/watch.log}
cd "$REPO" || exit 2

task_state() {
  # One Task read (verified get_task), not the Project list: cheaper and shorter store locks.
  uv run --locked python -I "$HERE/api.py" GET "/api/v1/product/projects/$PROJECT_ID/tasks/$TASK_ID" 2>/dev/null \
    | python3 -c 'import json,sys
raw=sys.stdin.read().split("\n",1)
status=raw[0].strip()
d=json.loads(raw[1]) if len(raw)>1 and raw[1].strip() else {}
print((d.get("task") or {}).get("state") or ("ABSENT" if status=="404" else "READ_ERROR"))' 2>/dev/null || echo "READ_ERROR"
}
owner_state() {
  uv run --locked python -I -m agent_harness.control_plane.operator --state-root "$ROOT" --runtime-id "$RUNTIME_ID" product-runtime-inspect 2>/dev/null \
    | python3 -c 'import json,sys
d=json.load(sys.stdin)["data"]; o=d.get("owner") or {}
print("%s:%s:%s" % (o.get("generation"), o.get("state"), d.get("recovery_only")))' 2>/dev/null || echo "READ_ERROR"
}

start=$(date +%s)
t0=$(task_state); o0=$(owner_state)
echo "$(date -u +%T) start task=$t0 owner=$o0" >> "$LOG"
while :; do
  timeout "$INTERVAL" tail -f /dev/null
  t=$(task_state); o=$(owner_state); now=$(date +%s)
  echo "$(date -u +%T) task=$t owner=$o" >> "$LOG"
  if [ "$t" != "$t0" ]; then echo "TASK_CHANGED $t0 -> $t (owner $o)"; exit 0; fi
  if [ "$o" != "$o0" ]; then echo "OWNER_CHANGED $o0 -> $o (task $t)"; exit 0; fi
  if [ -n "$OWNER_PID" ] && ! ps -p "$OWNER_PID" >/dev/null; then echo "OWNER_PROCESS_EXITED (task $t, owner $o)"; exit 0; fi
  if [ $((now - start)) -ge "$HEARTBEAT" ]; then echo "HEARTBEAT ${HEARTBEAT}s: task=$t owner=$o"; exit 0; fi
done
