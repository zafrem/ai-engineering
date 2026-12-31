#!/bin/sh
# First-time setup on a Mac.  ./setup.sh [--media] [--app]
set -e
cd "$(dirname "$0")"
media=0; app=0
for a in "$@"; do
  case "$a" in --media) media=1 ;; --app) app=1 ;; *) echo "usage: ./setup.sh [--media] [--app]"; exit 2 ;; esac
done

[ "$(uname)" = Darwin ] || { echo "macOS is required"; exit 1; }
command -v python3 >/dev/null || { echo "python3 is required (xcode-select --install, or brew install python)"; exit 1; }
command -v git >/dev/null || { echo "git is required"; exit 1; }

echo "== dashboard"
[ -x server/.venv/bin/python ] || python3 -m venv server/.venv
server/.venv/bin/pip install -q -r server/requirements.txt

if [ $media = 1 ]; then
  echo "== video worker"
  [ -x workers/media/.venv/bin/python ] || python3 -m venv workers/media/.venv
  workers/media/.venv/bin/pip install -q -r workers/media/requirements.txt
fi
if [ $app = 1 ]; then
  echo "== menu bar app"
  PYTHON="${PYTHON:-$(command -v python3.12 || command -v python3)}" server/build_app.sh
fi

echo "== tools"
check() { if command -v "$1" >/dev/null; then echo "  ok       $1"; else echo "  missing  $1  ($2)"; fi; }
check claude "agent: install Claude Code, or use agy"
check agy "agent: optional if you have claude"
check gh "GitHub status: brew install gh, then gh auth login"
if [ $media = 1 ]; then
  check ffmpeg "brew install ffmpeg"
  [ -d "/Applications/Google Chrome.app" ] && echo "  ok       Google Chrome" || echo "  missing  Google Chrome"
fi

echo
echo "Next: cd server && .venv/bin/python agents.py"
[ $media = 1 ] && echo "Video: python3 server/media_setup.py use ~/my-channel" || true
