#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if command -v token-meter >/dev/null 2>&1; then
    echo 'A token-meter command is already on PATH. Check its location before installing.' >&2
    exit 1
fi
uv tool install .
