#!/usr/bin/env bash
# Run from the repository root, with the selected Python interpreter in $1.
set -euo pipefail
python=${1:?Python interpreter required}
root=${PROOFLOOP_WASI_DIR:?Set a private persistent runtime directory}
mkdir -p "$root"
export XDG_CACHE_HOME="$root/cache"
version=$(sha256sum scripts/install-wasi.sh api/wasi_case.py)
if [[ -f "$root/ready" && "$(cat "$root/ready")" == "$version" ]]; then
  exit 0
fi
fetch() {
  if ! echo "$2  $root/$1" | sha256sum --check --status 2>/dev/null; then
    curl --retry 2 --connect-timeout 6 --max-time 30 -fsSL "$3" -o "$root/$1.tmp"
    echo "$2  $root/$1.tmp" | sha256sum --check
    mv "$root/$1.tmp" "$root/$1"
  fi
}
fetch py.zip b8a63559c56760bbdc310dedb74fd69d10bcbafae26b705bea0ad353ad256888 https://github.com/brettcannon/cpython-wasi-build/releases/download/v3.15.2/python-3.15.2-wasi_sdk-33.zip
fetch qjs.wasm 2c218412cb8b17e46ee91bea7556ec38f5b9b6bd6312fddd3ceeed14aa71eaaa https://github.com/quickjs-ng/quickjs/releases/download/v0.18.0/qjs-wasi.wasm
"$python" -m zipfile -e "$root/py.zip" "$root"
"$python" -m api.wasi_case --warm
printf '%s\n' "$version" >"$root/ready"
