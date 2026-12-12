#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [[ ! -x .venv/bin/python && ! -f .venv/Scripts/python.exe ]]; then
    if command -v uv >/dev/null 2>&1; then
        uv venv --python 3.11
    else
        "${PYTHON:-python3}" -m venv .venv
    fi
fi
if [[ -f .venv/Scripts/python.exe ]]; then
    python=.venv/Scripts/python.exe
else
    python=.venv/bin/python
fi
"$python" -c 'import sys; sys.exit("PatchProof needs Python 3.11 or later") if sys.version_info < (3, 11) else None'
if ! cmp -s requirements.txt .venv/.patchproof-requirements; then
    if command -v uv >/dev/null 2>&1; then
        uv pip install --python "$python" -r requirements.txt
    else
        "$python" -m pip install -r requirements.txt
    fi
    cp requirements.txt .venv/.patchproof-requirements
fi
if ! "$python" -c 'from pathlib import Path
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    path = Path(p.chromium.executable_path)
    if not path.is_file() or not any(path.parent.parent.parent.glob("chromium_headless_shell-*")):
        raise SystemExit(1)'
then
    "$python" -m playwright install chromium
fi
exec "$python" -m uvicorn app.main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}"
