#!/usr/bin/env bash
# Reproduce every result.
#   ./run.sh             use the processed games included in the repo
#   ./run.sh --download  collect the games from the Chess.com API again first
set -euo pipefail
cd "$(dirname "$0")"

if [ $# -gt 0 ] && [ "$1" != "--download" ]; then
  echo "Usage: ./run.sh [--download]" >&2
  exit 2
fi

PYTHON="${PYTHON:-python3}"
if [ ! -x .venv/bin/python ]; then
  "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
    echo "Python 3.11 or newer is needed. Set PYTHON=/path/to/python3.11 and try again." >&2
    exit 1
  }
  "$PYTHON" -m venv .venv
fi
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt

step() { printf '\n=== %s ===\n' "$1"; }

if [ "${1:-}" = "--download" ]; then
  step "Collecting games from the Chess.com API"
  .venv/bin/python src/collect.py
  step "Calculating pre-game ratings"
  .venv/bin/python src/build_games.py
fi
step "Building features"
.venv/bin/python src/features.py
step "Checking for leaks"
.venv/bin/python -m pytest -q tests
step "Comparing models by rolling validation"
.venv/bin/python src/models.py
step "Scoring the test set"
.venv/bin/python src/final_test.py
