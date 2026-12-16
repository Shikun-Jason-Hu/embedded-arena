#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/demo"
export PATH="$HOME/project/embedded-arena-fpaa/.venv/bin:$PATH"
export PYTHONPATH="$PWD"
export PYTHONDONTWRITEBYTECODE=1
exec bash scripts/run_fpaa_demo.sh "$@"
