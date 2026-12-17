#!/usr/bin/env bash
# --check-config still configures the scope. It exits before model startup
# and board programming. A full run holds a passing waveform until Ctrl+C.
set -euo pipefail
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
    scope_node() {
        lsusb -d f4ec:1017 | awk '{sub(/:$/,"",$4); print "/dev/bus/usb/"$2"/"$4}'
    }
    node=$(scope_node || true)
    if [[ -c "$node" && ! -w "$node" ]]; then
        group=$(stat -c %G "$node")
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

runs="${XDG_STATE_HOME:-$HOME/.local/state}/embedded-arena/fpaa-live/runs"
mkdir -p "$runs"
dir=$(mktemp -d "$runs/run.XXXXXXXX")
echo "Run artifacts: $dir"
mkdir "$dir/setup"
cp scripts/run_fpaa_demo.sh "$config" data/analog/oscillator-demo-{profile,buggy}.json embedded_arena/run.py \
    embedded_arena/checks/analog_synthesis.py embedded_arena/hardware/analog/{acquisition,compiler,sds804x,fpaa/remote}.py "$dir/setup/"
# Keep tee alive across the presentation interrupt so the terminal log
# includes the release message as Arena unwinds its hardware contexts.
embedded-arena "${args[@]}" --output-dir "$dir/results" --sandbox-path "$dir/sandbox" \
    2>&1 | (trap '' INT; exec tee "$dir/terminal.log")
