#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
export REPLAY="${REPLAY:-1}"
if [[ "$REPLAY" == 1 ]]; then
    export PATCHPROOF_DATA_DIR="${PATCHPROOF_DATA_DIR:-data/replay}"
    if [[ -f .venv/Scripts/python.exe ]]; then
        python=.venv/Scripts/python.exe
    else
        python=.venv/bin/python
    fi
    if [[ ! -x "$python" ]]; then
        printf '%s\n' 'Run ./run.sh once to install dependencies and Chromium before going offline.' >&2
        exit 1
    fi
    exec "$python" -m uvicorn app.main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}"
fi
exec bash ./run.sh
