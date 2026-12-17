# Native PiKa FPAA oscillator benchmark

Run from a checkout of `fpaa-native-integration`. The official benchmark launcher is [scripts/run_fpaa_demo.sh](../scripts/run_fpaa_demo.sh). A full run uses a paid model, compiles real designs and programs the board. Configuration preflight also changes scope settings. For software-only verification use the offline tests below.

## What runs where

1. The launcher invokes the installed `embedded-arena run` command with the [oscillator benchmark](../configs/benchmarks/analog/pika/oscillator/hil.yaml). [Arena](../embedded_arena/run.py) resolves the empty environment, loads [analog_synthesis.py](../embedded_arena/checks/analog_synthesis.py) by name and runs preflight before constructing the model.
2. The network-disabled sandbox receives one [seed](../data/analog/oscillator-demo-buggy.json) as `circuit.json`. The agent submits `{"circuit_path":"circuit.json"}`. Arena supplies the [profile](../data/analog/oscillator-demo-profile.json) on the host. The first submission must equal the parsed seed (80 kHz, 1.25 V/V). Later proposals can change only frequency_setting (40–800 kHz) and gain_setting (0.1–10 V/V). The host checks UTF-8 JSON, an 8 KiB limit, unique keys, numeric bounds and the complete fixed topology.
3. The [host compiler](../embedded_arena/hardware/analog/compiler.py) hashes a canonical circuit snapshot, serializes jobs under a lock, stages the request and profile on a Windows drive and launches the configured [PowerShell worker](../scripts/windows/compile_an231e04.ps1). AD2 builds OscillatorSine → GainInv → IOCell1. The profile specifies CAM contacts, clocks and a four-chip chain. The host verifies request identity, build, receipt status, AHF size, digest and framing before publishing design.ahf. The check also compares Windows process snapshots.
4. [Acquisition](../embedded_arena/hardware/analog/acquisition.py) verifies the Siglent settings and opens one [SSH session](../embedded_arena/hardware/analog/fpaa/remote.py). The worker owns the Pi lock and uses the [local driver](../embedded_arena/hardware/analog/fpaa/pika.py) for reset, clock control, SPI and pin reads. The AHF crosses SSH as Base64. The decoded configuration must fit one 4096-byte transfer. The check requires CFGFLG_B, ACTIVATE and ERR_B high.
5. The host reads the [SDS804X](../embedded_arena/hardware/analog/sds804x.py) directly, independent of SSH. Arena returns measured feedback for valid misses. On a pass the launcher stops early, resumes continuous display and retains the Pi session through summary publication. Press Ctrl+C once during the hold and wait for the shell prompt. Failed publication skips the hold. Session cleanup releases the instruments and board lock.

## Prepare the workstation

Use Windows with licensed AnadigmDesigner2 2.8.0.10, the AN231E04 library and working COM registration under the intended user. Confirm OscillatorSine and GainInv are available. Resolve first-run dialogs and close interactive designs normally. Check registration in Windows PowerShell with `[bool][Type]::GetTypeFromProgID('AnadigmDesigner2.Application')`. Registration alone does not prove compilation works.

Use WSL2 Ubuntu with Windows interop, Python 3.10 or newer (3.12 for the offline suite), Git, OpenSSH, and working Docker access for the regular user. Keep the checkout in the WSL filesystem. The sandbox may need network access for its initial image build before the isolated trial. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[providers,usbtmc,dev]'
docker ps
```

Use an existing prepared environment if available. The USB extra and libusb are only needed for USB. No interactive COM bridge or signal generator is required by the benchmark.

Stage the single-job worker on a local Windows drive outside synchronized folders. The native launcher does not refresh this copy. Verify it after switching commits or computers.

```bash
win_profile=$(powershell.exe -NoProfile -NonInteractive -Command '$env:USERPROFILE' | tr -d '\r')
shared="$(wslpath -u "$win_profile")/EmbeddedArena/FPAA"
mkdir -p "$shared/jobs"
cp -n scripts/windows/compile_an231e04.ps1 "$shared/"
cmp scripts/windows/compile_an231e04.ps1 "$shared/compile_an231e04.ps1"
printf '%s\n' "$shared"
```

If the copies differ, review the deployed version before replacing it. Both the script and job directory must resolve through wslpath. Keep Windows job logs and recovery state on their original workstation.

## Raspberry Pi and scope

Use the bench-approved PiKa wiring and the same worker revision as the host. The remote worker selects remapped chip select. On the documented Pi 5 setup the SPI configuration in `/boot/firmware/config.txt` uses `dtoverlay=spi0-1cs,cs0_pin=7` in place of `dtparam=spi=on`. Reboot after adjusting the overlay. This leaves BCM 8 under manual GPIO control. Verify the intended board and overlay before changing an existing installation.

Install the checkout in the remote interpreter environment, for example `python -m pip install -e .` from its root. Provide spidev and a board-compatible RPi.GPIO backend. Verify access to GPIO and /dev/spidev0.0. Provision the shared lock at boot with this entry in `/etc/tmpfiles.d/analogarena-pika.conf`, substituting the actual account and group:

```text
f /run/lock/analogarena-pika.lock 0600 pika pika -
```

Apply with `sudo systemd-tmpfiles --create /etc/tmpfiles.d/analogarena-pika.conf` on the Pi. Verify the SSH fingerprint independently, configure key authentication and keep noninteractive stdout free of login banners. An import-only check from WSL is:

```bash
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes pika-pi \
  '/home/pika/.venv/bin/python -c "import spidev, RPi.GPIO, embedded_arena.hardware.analog.fpaa.remote"'
```

Starting the controller itself claims the board and asserts reset. Local programming tools bypass the worker lock. Do not operate them concurrently.

The profile uses J10 FPAA0_O1P_TP to scope CH1 with the documented common ground at Pi pin 39. Verify the physical probe switch at 1×. The scope is configured for DC, 1 MΩ, 0.5 V/div, −1.5 V offset, 100 µs/div and a rising trigger at 1.5 V. An ESP32 is not part of the scoring path.

Choose one connection:

- **LAN** uses the scope hostname or IP with TCP port 5025.
- **USB** uses PyVISA-py, PyUSB and libusb. For WSL use Windows `usbipd list`, bind the correct unshared device once with `usbipd bind --busid BUSID` as administrator, then `usbipd attach --wsl --busid BUSID`. Check `lsusb -d f4ec:1017` in WSL. Discover the resource with `python -c 'from embedded_arena.hardware.analog.usbtmc import discover_usbtmc; print(discover_usbtmc())'`. Verify user access. The launcher can temporarily change the detected scope device group to plugdev and attempts to restore it on exit.

## Configuration and execution

Copy [.env.example](../.env.example) to a private .env if absent. Substitute real paths, SSH alias and one scope endpoint. Keep credentials outside version control.

```dotenv
ANALOG_DEMO_PS=/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe
ANALOG_DEMO_SCRIPT=/mnt/c/Users/WINDOWS_USER/EmbeddedArena/FPAA/compile_an231e04.ps1
ANALOG_DEMO_JOB_ROOT=/mnt/c/Users/WINDOWS_USER/EmbeddedArena/FPAA/jobs
ANALOG_DEMO_PI=pika-pi
ANALOG_DEMO_PI_PYTHON=/home/pika/.venv/bin/python
ANALOG_DEMO_SCOPE_HOST=SCOPE_HOSTNAME
ANALOG_DEMO_SCOPE_USB=
```

For USB, clear the host and enter the discovered VISA name. Provide OPENAI_API_KEY privately for a live run.

**Offline verification** uses local fixtures, fake transports and subprocesses. Run in Bash with the project dependencies and pytest installed.

```bash
python -m pytest -q tests
python scripts/check_configs.py
python scripts/check_docs_links.py
```

**Scope preflight** runs `bash scripts/run_fpaa_demo.sh --check-config`. It validates the sandbox, profile, compiler paths, recovery state and Pi host setting and configures the scope. It does not test SSH, COM export, model credentials or Pi programming.

**Live benchmark** runs `bash scripts/run_fpaa_demo.sh` once authorized. It selects OpenAI GPT-5.4 with low reasoning, one trial and up to five iterations including the baseline. It snapshots the sandbox and holds the first pass. The launcher creates a fresh output directory each time.

## Measurement and scoring

After one second of settling and five seconds of continuous acquisition, the scope arms a single trigger. The host reads the stopped record, converts signed ADC codes using WAVEDESC gain, offset and probe ratio, and rebuilds timestamps from the interval and origin. Native FREQ and PKPK are queried on the same record, up to 16 attempts 0.2 seconds apart for unavailable readings. Native Vpp must agree with the sample range within 0.05 V. Native frequency is diagnostic.

The host checks probe ratio, finite samples, stopped state, sample interval ≤200 ns and median voltage between 0 and 3.3 V. The scorer requires matching CH1 arrays, 2–16,384 uniformly spaced samples, at least 0.25 Vpp, 40–800 kHz, ten cycles, ten samples per cycle and FFT spacing strictly below 1,500 Hz. The 0.1 and 99.9 percentiles must lie within −0.3 to 3.6 V. Time outside 0.15–2.85 V is diagnostic. These are software acceptance criteria, not electrical ratings.

[Waveform calculations](../embedded_arena/hardware/analog/measurements.py) use the strongest nonzero FFT bin after subtracting the mean and the full sample maximum minus minimum. Let df be absolute error from 100,000 Hz and dv absolute error from 2.6 Vpp.

```text
score = (max(0, 1 - df/50000) + max(0, 1 - dv/1.5)) / 2
pass  = df <= 1500 and dv <= 0.2
```

A high mean score alone cannot pass. A valid miss provides feedback. Invalid physical evidence aborts evaluation. Keep YAML targets consistent with the profile if recalibrating.

## Evidence and troubleshooting

The launcher prints a private run directory under `${XDG_STATE_HOME:-$HOME/.local/state}/embedded-arena/fpaa-live/runs/`. Inspect terminal.log, setup/, results/summary.json and results/trial_0/iter_N/. Depending on progress, the iteration contains circuit.json, design.ahf, compile-result.json, hardware-timing.jsonl, waveform.npz, wavedesc.bin, scope.json and iter_result.json. Use request and acquisition IDs to correlate records. The live display after a pass is separate from the saved record.

| Symptom | Check |
|---|---|
| Command unavailable | Activate the correct environment and verify the editable install and Docker access. |
| AD2 busy, timeout or recovery pending | Inspect the job named in `${XDG_STATE_HOME:-$HOME/.local/state}/embedded-arena/analog-demo/recovery-required.json`, process.json, stdout.log, stderr.log and result.json if present. Check Windows process identities and unsaved work. Resolve ownership and verify the worker has stopped before manual recovery. Never clear markers or kill processes as routine cleanup. |
| Board busy or SSH failure | Verify the host key, remote interpreter, permissions, lock owner and clean stdout. Release an existing hold normally. Keep the lock file in place. |
| Activation failure | Check the intended AHF, board configuration, remapped SPI overlay and reported pin levels before retrying. |
| Trigger or scalar failure | Check probe switch, source, coupling, timebase and trigger. Inspect saved waveform and descriptor. Do not splice measurements from different records. |
| Unexpected score | Recompute from saved samples and check FFT resolution, clipping, units and both pass bands. |
| Host migration | Recreate the environment, SSH trust, Windows paths and scope attachment. Compare the deployed worker with the checkout before preflight. |

## Supporting interfaces

The benchmark uses the single-job PowerShell worker. The [interactive AD2 wrapper](../embedded_arena/hardware/analog/ad2_wrapper.py) offers a separate design API for development. Under WSL it uses the [session server](../scripts/windows/ad2_session_server.ps1) over standard streams. Do not point ANALOG_DEMO_SCRIPT at the session server. Close interactive sessions before running the benchmark.

The [SDG1022X driver](../embedded_arena/hardware/analog/sdg1022x.py) is available for independent instrument work. The oscillator benchmark needs no external generator. The driver expects independent channels, normal polarity and a high-impedance load. It verifies readback before enabling an output and attempts to disable outputs it enabled on close. Its host limits are 1–100,000 Hz, 0.01–1 Vpp and at most 1 V for the absolute DC offset plus half the peak-to-peak swing.

The [SCPI transport](../embedded_arena/hardware/analog/_scpi.py) bounds binary payloads by their declared length. [USBTMC](../embedded_arena/hardware/analog/usbtmc.py) shares a VISA manager across active instruments and reassembles partial USB transfers. A truncated response invalidates the session. Reconnect before retrying and keep the original failed capture for diagnosis.
