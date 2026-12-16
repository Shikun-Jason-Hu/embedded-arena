#!/usr/bin/env bash
set -euo pipefail
cd "$HOME/project/embedded-arena-fpaa"
root=$(cd -- "$(dirname -- "$0")" && pwd)
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD"
export ANALOG_DEMO_PI='pika-pi'
export ANALOG_DEMO_PI_PYTHON='/home/jason/.venv/bin/python'
export CLI_LLM_SCRIPT="$root/responses.jsonl"
.venv/bin/python - "$CLI_LLM_SCRIPT" <<'PY'
import json
import sys
from pathlib import Path
target = Path(sys.argv[1])
candidate = Path("data/analog/oscillator-demo-reference.json").read_text()
submit = {"content": {"circuit_path": "circuit.json"}}
rows = [submit, {"tool_calls": [{"name": "WRITE_FILE", "arguments": {
    "path": "circuit.json", "text": candidate}}]}, submit]
target.write_text("".join(json.dumps(row) + "\n" for row in rows))
PY
.venv/bin/python "$root/run-scripted.py" \
    configs/benchmarks/analog/pika/oscillator/hil.yaml \
    --llm cli/scripted --trials 1 --iterations 2 \
    --output-name fpaa-physical-scripted \
    --output-dir "$root/results" --sandbox-path "$root/sandbox"
