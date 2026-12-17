#!/usr/bin/env bash
# File: run_fpaa_demo.sh
# Purpose: Launch the native oscillator benchmark or its instrument preflight.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# --check-config still configures the scope. It exits before model startup
# and board programming. A full run holds a passing waveform until Ctrl+C.
set -euo pipefail
# Keep copied inputs, terminal output and run artifacts private to this user.
umask 077
cd "$(dirname "$0")/.."
if (( $# > 1 )) || [[ $# == 1 && $1 != --check-config ]]; then
    echo "Usage: bash scripts/run_fpaa_demo.sh [--check-config]" >&2
    exit 2
fi
[[ ! -x .venv/bin/embedded-arena ]] || export PATH="$PWD/.venv/bin:$PATH"
export LLM_TIMEOUT_SECONDS="${LLM_TIMEOUT_SECONDS:-120}"
export PYTHONUNBUFFERED=1
config=configs/benchmarks/analog/pika/oscillator/hil.yaml
args=(run "$config" --llm openai/gpt-5.4 --reasoning low --trials 1 --iterations 5
      --stop-on-pass --hold-on-pass --snapshot-sandbox --output-name fpaa-physical-openai)

# On WSL, usbipd may attach the shared scope as root:root. Restore its original group.
if [[ -n ${WSL_DISTRO_NAME:-} ]] && command -v lsusb >/dev/null; then
    # Print the current USB device path for the scope ID so reattachment can be detected.
    scope_node() {
        lsusb -d f4ec:1017 | awk '{sub(/:$/,"",$4); print "/dev/bus/usb/"$2"/"$4}'
    }
    node=$(scope_node || true)
    if [[ -c "$node" && ! -w "$node" ]]; then
        group=$(stat -c %G "$node")
        # Restore the saved group on exit only if discovery still resolves to the same node.
        restore_group() {
            if [[ "$(scope_node || true)" == "$node" && -c "$node" ]]; then
                wsl.exe -d "$WSL_DISTRO_NAME" -u root -- chgrp "$group" "$node"
            fi
        }
        trap restore_group EXIT
        wsl.exe -d "$WSL_DISTRO_NAME" -u root -- chgrp plugdev "$node"
        test -w "$node"
    fi
fi
if [[ $# == 1 ]]; then
    embedded-arena "${args[@]}" --check-config
    exit
fi

# Allocate a separate results tree so rerunning the demo preserves previous evidence.
runs="${XDG_STATE_HOME:-$HOME/.local/state}/embedded-arena/fpaa-live/runs"
mkdir -p "$runs"
dir=$(mktemp -d "$runs/run.XXXXXXXX")
echo "Run artifacts: $dir"
mkdir "$dir/setup"
# Snapshot the launcher and selected evaluation sources beside this run's artifacts.
cp scripts/run_fpaa_demo.sh "$config" data/analog/oscillator-demo-{profile,buggy}.json embedded_arena/run.py \
    embedded_arena/checks/analog_synthesis.py embedded_arena/hardware/analog/{acquisition,compiler,sds804x,fpaa/remote}.py "$dir/setup/"
# Keep tee alive across the presentation interrupt so the terminal log
# includes the release message as Arena unwinds its hardware contexts.
embedded-arena "${args[@]}" --output-dir "$dir/results" --sandbox-path "$dir/sandbox" \
    2>&1 | (trap '' INT; exec tee "$dir/terminal.log")
