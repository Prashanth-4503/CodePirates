#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${PROOFLOOP_WASI_DIR:?Provide a prepared WASI runtime}"
work=$(mktemp -d /tmp/pl-rehearsal-XXXXXXXX)
export PATH
cleanup(){
  if [[ -n ${api_pid:-} ]]; then kill "$api_pid" || true; wait "$api_pid" || true; fi
  if [[ -n ${cache_pid:-} ]]; then kill "$cache_pid" || true; wait "$cache_pid" || true; fi
  if [[ -f "$work/db/postmaster.pid" ]]; then pg_ctl -D "$work/db" -m fast stop; fi
  rm -rf "$work"
}
trap cleanup EXIT
initdb -D "$work/db" --no-locale -E UTF8 -U rehearsal -A trust >/dev/null
pg_ctl -D "$work/db" -o "-k $work -h ''" -l "$work/db.log" -w start || { cat "$work/db.log"; exit 1; }
redis-server --port 0 --dir "$work" --unixsocket "$work/redis.sock" --save "" --appendonly no >"$work/redis.log" &
cache_pid=$!
local_python(){
  exec env -i PATH="$PATH" HOME="$work" PYTHONPATH=.:tests PYTHONDONTWRITEBYTECODE=1 \
    DATABASE_URL="postgresql://rehearsal@/postgres?host=$work" REDIS_URL="unix://$work/redis.sock" \
    API_SOCKET="$work/api.sock" PROOFLOOP_WASI_DIR="$PROOFLOOP_WASI_DIR" \
    HF_HUB_OFFLINE=1 python -u "$@"
}
local_python docs/rehearsal/server.py &
api_pid=$!
for ((i=0; i<200; i++)); do [[ -S "$work/api.sock" ]] && break; sleep .1; done
(local_python docs/rehearsal/burst.py "${1:-100}")
