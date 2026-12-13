#!/usr/bin/env bash
set -euo pipefail

export HF_HOME=/vercel/sandbox/model-cache
export TIKTOKEN_ENCODINGS_BASE="$HF_HOME/tokenizer"
export SQLITE_PATH=/vercel/sandbox/proofloop-data/assessment.sqlite3
export OMP_NUM_THREADS=1
venv=/vercel/sandbox/proofloop-venv

export PATH="$HOME/.local/bin:$PATH"
if ! test -x "$venv/bin/python"; then
  if ! command -v uv >/dev/null; then
    curl --fail --silent --show-error --location https://astral.sh/uv/install.sh | sh
  fi
  uv venv --python 3.12 "$venv"
fi
dependencies=$(sha256sum requirements.txt requirements-laya.txt)
if [[ ! -f "$venv/proofloop-requirements" || "$(cat "$venv/proofloop-requirements")" != "$dependencies" ]]; then
  uv pip install --python "$venv/bin/python" --index-url https://download.pytorch.org/whl/cpu torch==2.8.0+cpu
  uv pip install --python "$venv/bin/python" -r requirements.txt -r requirements-laya.txt
  "$venv/bin/python" -m api.preload
  printf '%s\n' "$dependencies" > "$venv/proofloop-requirements"
fi
export HF_HUB_OFFLINE=1

# Install in the persistent volume. Fall back to the original isolated backend
# when a release asset is unavailable. Never execute submissions on the host.
export PROOFLOOP_WASI_DIR=/vercel/sandbox/proofloop-wasi-51
if ! ( "$venv/bin/python" -c 'import wasmtime' 2>/dev/null ||
       uv pip install --python "$venv/bin/python" wasmtime==51.0.0 ) ||
   ! bash scripts/install-wasi.sh "$venv/bin/python"; then
  echo "WASI provisioning failed. Using isolated per-case runner." >&2
  unset PROOFLOOP_WASI_DIR
fi
if [[ -z "${REDIS_URL:-}" ]]; then
  export CACHE_BINARY=/vercel/sandbox/redis-server-8.12.2
  cache_dir=$(mktemp -d)
  export REDIS_URL="unix://$cache_dir/redis.sock"
  # Private, memory-only socket. Installation and restarts never delay API boot.
  (
    if ! test -x "$CACHE_BINARY"; then
      "$venv/bin/python" -c "import zstandard" 2>/dev/null || uv pip install --python "$venv/bin/python" zstandard==0.25.0
      "$venv/bin/python" scripts/sandbox-redis.py
    fi
    while true; do
      env -i PATH="$PATH" "$CACHE_BINARY" --port 0 --unixsocket "$cache_dir/redis.sock" --unixsocketperm 700 \
        --dir "$cache_dir" --maxmemory 64mb --maxmemory-policy allkeys-lru --save "" --appendonly no || true
      sleep 15
    done
  ) &
fi
exec "$venv/bin/python" -m uvicorn api.main:app --host 0.0.0.0 --port 8765 --timeout-keep-alive 65
