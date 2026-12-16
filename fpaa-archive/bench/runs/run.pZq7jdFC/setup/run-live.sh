#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$HOME/project/embedded-arena-fpaa"
launcher=$(cd -- "$(dirname -- "$0")" && pwd)
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD"
export ANALOG_DEMO_PI='pika-pi'
export ANALOG_DEMO_PI_PYTHON='/home/jason/.venv/bin/python'
export LLM_TIMEOUT_SECONDS=120
unset CLI_LLM_SCRIPT

mapfile -t usb_nodes < <(lsusb -d f4ec:1017 | awk '{sub(/:$/,"",$4); print "/dev/bus/usb/"$2"/"$4}')
if (( ${#usb_nodes[@]} != 1 )); then
    echo 'Expected one SDS804X HD attached to WSL. Check usbipd.exe list.' >&2
    exit 1
fi
node=${usb_nodes[0]}
if [[ ! -w "$node" ]]; then
    group=$(stat -c %G "$node")
    restore_usb_group() {
        local current_node
        current_node=$(lsusb -d f4ec:1017 | awk 'NR==1 {sub(/:$/,"",$4); print "/dev/bus/usb/"$2"/"$4}')
        if [[ "$current_node" == "$node" && -c "$node" ]]; then
            wsl.exe -d Ubuntu-24.04 -u root -- chgrp "$group" "$node"
        fi
    }
    trap restore_usb_group EXIT
    wsl.exe -d Ubuntu-24.04 -u root -- chgrp plugdev "$node"
    test -w "$node"
fi

demo_args=(
    configs/benchmarks/analog/pika/oscillator/hil.yaml
    --llm openai/gpt-5.4 --reasoning low --trials 1 --iterations 5
    --stop-on-pass --snapshot-sandbox --output-name fpaa-physical-openai
)
if [[ $# == 1 && $1 == --check-config ]]; then
    .venv/bin/python "$launcher/run-live.py" --check-config "${demo_args[@]}"
    exit
fi
if [[ $# != 0 ]]; then
    echo "Usage: bash $0 [--check-config]" >&2
    exit 2
fi

runs_dir="$HOME/.local/state/embedded-arena/fpaa-live/runs"
mkdir -p "$runs_dir"
run_dir=$(mktemp -d "$runs_dir/run.XXXXXXXX")
printf 'Run artifacts: %s\n' "$run_dir"
mkdir "$run_dir/setup"
cp "$launcher/run-live.py" "$launcher/run-live.sh" data/analog/oscillator-demo-profile.json \
    data/analog/oscillator-demo-buggy.json "${demo_args[0]}" embedded_arena/run.py \
    embedded_arena/checks/analog_synthesis.py embedded_arena/hardware/analog/fpaa/remote.py "$run_dir/setup/"
.venv/bin/python -u "$launcher/run-live.py" "${demo_args[@]}" \
    --output-dir "$run_dir/results" --sandbox-path "$run_dir/sandbox" \
    2>&1 | (trap '' INT; exec tee "$run_dir/terminal.log")
