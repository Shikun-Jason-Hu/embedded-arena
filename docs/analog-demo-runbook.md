# Oscillator debugging demo runbook

Run Ubuntu commands in the Embedded Arena checkout on the WSL Linux filesystem. Steps marked **after implementation** depend on the [proposed files](analog-demo-implementation.md). The CLI syntax is from the current repository. Windows, WSL2 and physical tests are unverified locally.

## Execution order and owners

Agree on the [interface handoff](analog-demo-interface.md#ownership-and-handoff) first. Follow the [daily schedule](analog-demo-checklist.md#dependencies-and-daily-milestones). Start with step 4 and A's local mock-hardware tests. The vendor expects to deliver AD2 on December 10. After initial independent bring-up, both developers work on installation, licensing, COM automation, the wrapper, and AHF validation. Start AD2-dependent steps when the software is available. Run steps 5–7 together once candidate-matched export, the Pi handoff, and capture are qualified. Both developers work on physical experiments, debugging and the demo. B operates the Pi and A runs the instruments and benchmark.

## 1. Install Windows, WSL and Docker prerequisites

In elevated Windows PowerShell, install Ubuntu if needed, restart if prompted, then confirm the distro version.

```powershell
wsl --install -d Ubuntu
wsl -l -v
```

Expect Ubuntu at version 2. Install Docker Desktop in Linux container mode, enable Ubuntu under WSL Integration, and install/register AD2 with the verified CAM library under the Windows bench account. Create a compiler job directory under that account's private Windows profile and verify its effective ACL. [WSL installation](https://learn.microsoft.com/en-us/windows/wsl/install) · [Docker WSL integration](https://docs.docker.com/desktop/features/wsl/) · [Okika software](https://okikadevices.com/pages/fpaa-design-software)

In Ubuntu:

```bash
sudo apt update
sudo apt install -y python3 python3-venv openssh-client
cd "$HOME/src/embedded-arena"  # replace with actual checkout
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
docker info --format '{{.OSType}}'
embedded-arena --help
embedded-arena doctor
python scripts/check_configs.py
python -m unittest discover -s tests -q
```

Expect `linux` from Docker and `run` and `doctor` in help. Doctor also checks unrelated digital benchmark prerequisites. Verify the real [Docker sandbox roundtrip and isolation](analog-synthesis-implementation-plan.md#d-exercise-the-existing-docker-sandbox-and-boundary). For USB/IP use `python -m pip install -e '.[dev,usbtmc]'` and the [USB/IP setup](analog-synthesis-implementation-plan.md#e-pi-ssh-and-scope-capture). Attach USB to WSL, outside Docker.

## 2. Verify AD2 activation and cleanup

Run under the licensed Windows account from WSL, with unrelated AD2 documents closed:

```bash
powershell.exe -NoProfile -NonInteractive -Command \
  '[Security.Principal.WindowsIdentity]::GetCurrent().Name; [Environment]::Is64BitProcess'
powershell.exe -NoProfile -NonInteractive -Command \
  '$ErrorActionPreference="Stop"; $app=New-Object -ComObject AnadigmDesigner2.Application; try { "AD2 activation OK" } finally { $app.Quit(0) }'
```

Expect Windows identity, process bitness and `AD2 activation OK`. Compare with native Windows if WSL fails. Use the confirmed PowerShell executable, including 32-bit if required. Run the existing [CAM/wiring/export probe](analog-synthesis-implementation-plan.md#b-com-registration-cam-wiring-and-ahf-export) and [timeout/recovery probe](analog-synthesis-implementation-plan.md#c-timeout-and-cleanup). The gain-to-gain probe establishes COM capability. Qualify the oscillator-to-amplifier fixture separately.

## 3. Compile independently on Windows and from WSL

**After implementation.** Set the operator variables in WSL. Replace paths, alias and LAN IP with the bench values. If using USB/IP, unset `ANALOG_DEMO_SCOPE_HOST` and set `ANALOG_DEMO_SCOPE_USB` to the discovered USB INSTR resource. Use exactly one scope transport.

```bash
export ANALOG_DEMO_JOB_ROOT='/mnt/c/Users/REPLACE/AppData/Local/EmbeddedArena/compiler-jobs'
export ANALOG_DEMO_PS='/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe'
export ANALOG_DEMO_SCRIPT='/mnt/c/Users/REPLACE/AppData/Local/EmbeddedArena/compile_an231e04.ps1'
export ANALOG_DEMO_PI='pika-pi'
export ANALOG_DEMO_PI_PYTHON='/home/pika/.venv/bin/python'
export ANALOG_DEMO_SCOPE_HOST='REPLACE_WITH_SCOPE_IP'
unset ANALOG_DEMO_SCOPE_USB
test -d "$ANALOG_DEMO_JOB_ROOT"
install -m 600 scripts/windows/compile_an231e04.ps1 "$ANALOG_DEMO_SCRIPT"
export DEMO_PROFILE_FILE="$PWD/data/analog/oscillator-demo-profile.json"
export DEMO_PROFILE_WIN_COPY="${ANALOG_DEMO_JOB_ROOT%/*}/oscillator-demo-profile.json"
install -m 600 "$DEMO_PROFILE_FILE" "$DEMO_PROFILE_WIN_COPY"
```

The check selects its profile through a repo-relative path fixed in YAML. The launcher stages a private copy for COM. The manual commands above use a separate operator copy. NTFS ACLs govern access. Use the approved script execution policy.

Stage a fresh request for each independent run using the **proposed callable**:

```bash
export DEMO_JOB="$(mktemp -d "$ANALOG_DEMO_JOB_ROOT/manual.XXXXXXXX")"
python - <<'PY'
import json, os
from pathlib import Path
from embedded_arena.hardware.analog.compiler import make_request

profile = json.loads(Path(os.environ["DEMO_PROFILE_FILE"]).read_text())
circuit = json.loads(Path("data/analog/oscillator-demo-reference.json").read_text())
Path(os.environ["DEMO_JOB"], "request.json").write_text(
    json.dumps(make_request(circuit, profile_id=profile["profile_id"])), encoding="utf-8")
PY
wslpath -w "$ANALOG_DEMO_SCRIPT"
wslpath -w "$DEMO_JOB"
wslpath -w "$DEMO_PROFILE_WIN_COPY"
```

From native Windows PowerShell, paste the three translated paths as arguments, in this order:

```powershell
& 'C:\Users\REPLACE\AppData\Local\EmbeddedArena\compile_an231e04.ps1' 'C:\Users\REPLACE\AppData\Local\EmbeddedArena\compiler-jobs\manual.REPLACE' 'C:\Users\REPLACE\AppData\Local\EmbeddedArena\oscillator-demo-profile.json'
$LASTEXITCODE
```

For the direct WSL comparison, repeat the staging block for a fresh directory, then run:

```bash
timeout 60s "$ANALOG_DEMO_PS" -NoProfile -NonInteractive \
  -File "$(wslpath -w "$ANALOG_DEMO_SCRIPT")" \
  "$(wslpath -w "$DEMO_JOB")" "$(wslpath -w "$DEMO_PROFILE_WIN_COPY")"
python -m json.tool "$DEMO_JOB/result.json"
```

Expect zero exit on a handled receipt, with `status: "ok"`, matched ID/digest, `backend: "ad2-com"` and fresh `design.ahf` for valid input. Repeat with the buggy fixture and disposable requests containing an invalid route or out-of-range setting. Rejected requests should report the relevant diagnostic and produce no accepted AHF.

To exercise the **actual WSL launcher** including AHF verification:

```bash
export DEMO_COMPILED_OUT="$(mktemp -d "$HOME/analog-compile.XXXXXXXX")"
python - <<'PY'
import json, os
from pathlib import Path
from embedded_arena.hardware.analog.compiler import compile_circuit, make_request
env = os.environ
profile_path = Path(env["DEMO_PROFILE_FILE"])
profile = json.loads(profile_path.read_text())
source = json.loads(Path("data/analog/oscillator-demo-reference.json").read_text())
result = compile_circuit(
    make_request(source, profile_id=profile["profile_id"]),
    job_root=Path(env["ANALOG_DEMO_JOB_ROOT"]), script=Path(env["ANALOG_DEMO_SCRIPT"]),
    profile_path=profile_path, powershell=Path(env["ANALOG_DEMO_PS"]),
    expected_build=profile["ad2"]["build"],
    destination=Path(env["DEMO_COMPILED_OUT"], "design.ahf"),
)
print(result.path, result.receipt["artifact"]["sha256"])
PY
```

After timeout inspect `${XDG_STATE_HOME:-$HOME/.local/state}/embedded-arena/analog-demo/recovery-required.json`. Use the [Windows PID and start-time procedure](analog-synthesis-implementation-plan.md#c-timeout-and-cleanup) before stopping an owned process. Close only the dedicated AD2 instance if attribution requires operator inspection. Prove a fresh standalone export before archiving and removing the recovery marker while no run holds the compiler lock. Discard timed-out output.

## 4. Verify Pi and scope independently

Developer B configures the Pi as in [PiKa setup](pika-fpaa.md) and [remote deployment](remote-pika.md), including remapped SPI, lock, host key and authorized WSL key. For first light use the known oscillator AHF with its documented physical wiring. Substitute an absolute path to an approved AHF if the sibling checkout is absent.

Set these bench-only variables even if the compiler is unavailable. Run from the repository root with its Python environment active. Substitute the verified endpoints.

```bash
export ANALOG_DEMO_PI='pika-pi'
export ANALOG_DEMO_PI_PYTHON='/home/pika/.venv/bin/python'
export ANALOG_DEMO_SCOPE_HOST='REPLACE_WITH_SCOPE_IP'
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$ANALOG_DEMO_PI" 'uname -s'
export DEMO_KNOWN_AHF="$(realpath ../pikapy/4osc.ahf)"
python - <<'PY'
import os
from embedded_arena.hardware.analog.fpaa.remote import RemotePiKaController
with RemotePiKaController(os.environ["ANALOG_DEMO_PI"],
                          remote_python=os.environ["ANALOG_DEMO_PI_PYTHON"]) as pi:
    print(pi.load_configuration(os.environ["DEMO_KNOWN_AHF"]))
    input("Keep open during scope capture. Press Enter to release the Pi: ")
PY
```

Alternatively on the Pi, from its Embedded Arena checkout, run `PYTHONPATH=. python3 examples/load_pika_configuration.py --chip-select-mode remapped /path/to/known.ahf`. Use one controller at a time. Record the AHF digest and all three raw status fields. Expect `err_b` high and compare the other readings with the fixture expectations. Confirm the physical waveform while the controller stays open.

Developer A checks scope and generator identity and SCPI control independently. Use the scope probe compensation signal or an approved generator signal and verify the generator settings and output shutdown. [Function generator setup](sdg1022x.md) Verify the probe attenuation and coupling. In a second WSL terminal, run the scope example with actual verified scale and trigger settings. Numbers below are bring-up placeholders.

```bash
PYTHONPATH=. python examples/check_sds804x.py "$ANALOG_DEMO_SCOPE_HOST" \
  --channels 1 --volts-per-div 0.5 --seconds-per-div 0.00005 --trigger-level 0
```

Expect scope ID, acquisition ID, sample count and interval. For USB/IP replace the host argument with `--usb "$ANALOG_DEMO_SCOPE_USB"`. Repeat twice on the actual FPAA output to verify re-arming. When compiled fixtures are available, measure them with the same bench settings. Verify the Pi lock releases after close.

## 5. Run the HIL check without an AI model

**After implementation**, with variables and verified profile in place:

```bash
unset CLI_LLM_SCRIPT
export DEMO_CFG='configs/benchmarks/analog/pika/oscillator/hil.yaml'
export DEMO_OUT="$(mktemp -d "$HOME/analog-demo-manual.XXXXXXXX")"
embedded-arena run "$DEMO_CFG" --llm cli/manual --iterations 1 --trials 1 \
  --output-dir "$DEMO_OUT"
```

At `cli-agent>` enter `:final {"circuit_path":"circuit.json"}`. Expect iteration 0 to compile the buggy seed, measure a valid but out-of-band signal and save score/metrics. Inspect the result rather than using shell exit status as a measurement pass.

## 6. Scripted two-iteration physical integration

**After implementation.** Generate a JSONL script outside the sandbox. This checks baseline → rewrite → fresh measurement using the operator's reference. It establishes physical integration rather than autonomous debugging.

```bash
export DEMO_SCRIPTED="$(mktemp "$HOME/analog-demo-cli.XXXXXXXX.jsonl")"
python - "$DEMO_SCRIPTED" <<'PY'
import json, sys
from pathlib import Path
reference = Path("data/analog/oscillator-demo-reference.json").read_text()
rows = [
    {"content": {"circuit_path": "circuit.json"}},
    {"tool_calls": [{"name": "WRITE_FILE", "arguments": {
        "path": "circuit.json", "text": reference}}]},
    {"content": {"circuit_path": "circuit.json"}},
]
Path(sys.argv[1]).write_text("".join(json.dumps(row) + "\n" for row in rows))
PY
export DEMO_OUT="$(mktemp -d "$HOME/analog-demo-scripted.XXXXXXXX")"
CLI_LLM_SCRIPT="$DEMO_SCRIPTED" embedded-arena run "$DEMO_CFG" \
  --llm cli/scripted --trials 1 --iterations 2 --output-dir "$DEMO_OUT"
```

Require different source and AHF digests, different acquisition IDs and two physical captures, with both metrics in band on the reference. The live trial must start fresh from the buggy seed.

## 7. Run the AI benchmark and inspect evidence

**After implementation.** Set a model available to the host provider. Example for OpenAI with `OPENAI_API_KEY` set on the host or in the private checkout `.env`:

```bash
unset CLI_LLM_SCRIPT
export DEMO_LLM='openai/REPLACE_WITH_ENABLED_MODEL'
export DEMO_OUT="$(mktemp -d "$HOME/analog-demo-live.XXXXXXXX")"
embedded-arena run "$DEMO_CFG" --llm "$DEMO_LLM" --trials 1 --iterations 3 \
  --output-dir "$DEMO_OUT"
find "$DEMO_OUT" -maxdepth 3 -type f | sort
python -m json.tool "$DEMO_OUT/trial_0/iter_0/iter_result.json"
python -m json.tool "$DEMO_OUT/summary.json"
```

Select the accepted revised iteration and inspect measurements and source changes:

```bash
export LAST=1  # choose the measured accepted revision, 1 or 2
diff -u "$DEMO_OUT/trial_0/iter_0/circuit.json" \
        "$DEMO_OUT/trial_0/iter_$LAST/circuit.json"
python - <<'PY'
import json, os
from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
run = Path(os.environ["DEMO_OUT"])
fig, axes = plt.subplots(2, 1, figsize=(8, 5), sharex=True, sharey=True,
                         layout="constrained")
for label, axis, index in zip(("Buggy baseline", "AI revision"), axes,
                              (0, int(os.environ["LAST"]))):
    folder = run / "trial_0" / f"iter_{index}"
    result = json.loads((folder / "iter_result.json").read_text())["analog_demo"]
    assert result["evidence"] == "physical", result
    with np.load(folder / "waveform.npz", allow_pickle=False) as waveform:
        t = waveform["time_s"]
        axis.plot((t - t[0]) * 1e3, waveform["voltage_v"])
    print(label, result["measurement"], result["capture"]["acquisition_id"])
    axis.set(title=label, xlabel="Time from record start (ms)", ylabel="Voltage (V)")
fig.savefig(run / "before-after.png", dpi=160)
PY
```

Inspect `compile-result.json` for compiler diagnostics, `run.log` for tool calls and failures, and `iter_result.json` and `summary.json` for physical metrics and scores. Archive source snapshots, compiler receipts, AHF digests and acquisition IDs. Follow the [live presentation checklist](analog-demo-checklist.md#live-demonstration-and-evidence).

## Reduced-scope demo on December 15

If licensing or compiler verification blocks candidate export, B runs step 4 with an approved existing AHF and records its digest, status, and clean reconnect. A saves repeated physical traces with capture IDs, scope settings, and measured frequency and Vpp. A separately runs the planned two-iteration mock benchmark with the compiler, Pi and scope replaced together in the test harness. Once the planned test exists, run `python -m unittest discover -s tests -p test_analog_demo_check.py -v` and save its feedback and score evidence. Physical HIL steps 5–7 require candidate exports. Review both sets of evidence together and list fresh candidate compilation and autonomous physical correction as unmet. If the bench cannot pass first light, present the verified stages and record the specific bench failure. If licensed manual exports are available for the exact candidates, use the [operator-assisted track](analog-demo-checklist.md#blockers-and-fallback). Capture both variants through step 4, substituting each candidate-matched AHF path, and preserve the request ID, source and AHF digests, operator steps, and acquisition IDs outside the automated HIL run.

## Local verification for this plan

Generic Linux passed all 54 existing tests and CLI help showed `run` and `doctor`. The run flags and CLI adapter responses were checked against source. All 12 Bash blocks and their embedded Python parsed. The six interface JSON examples parsed, and the request digest and mock AHF metadata matched their source bytes. Earlier verification on this checkout validated 23 configs with zero errors and 16 existing missing-asset warnings. Docker, PowerShell, WSL interop and the bench were unavailable. Proposed launcher/check entry points and physical results are pending implementation and bench verification.
