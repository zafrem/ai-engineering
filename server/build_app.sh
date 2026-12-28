#!/bin/sh
# Builds dist/AI Tasks.app. Needs a Python 3.10+ (PYTHON=... to choose).
set -e
cd "$(dirname "$0")"
PYTHON="${PYTHON:-/opt/homebrew/bin/python3.12}"
[ -x .venv-app/bin/python ] || "$PYTHON" -m venv .venv-app
.venv-app/bin/pip install -q -r requirements.txt -r requirements-app.txt
.venv-app/bin/pyinstaller --noconfirm --log-level WARN app.spec
echo "built: $PWD/dist/AI Tasks.app"
