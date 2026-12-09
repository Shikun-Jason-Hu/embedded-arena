# Analog synthesis implementation plan

**Target demonstration: Tuesday, December 15, 2026.** The release demo uses the fixed oscillator/amplifier benchmark in the [demo design](analog-demo-design.md). The authored CAM-graph synthesis described in this document is follow-on scope. The December 15 demo has a reduced-scope known-AHF and mock path if fresh candidate compilation remains unavailable. Use WSL2 Ubuntu and Docker Desktop for the harness, Linux OpenSSH for Pi communication, and LAN SCPI for first light where available.

See the [investigation](analog-synthesis-investigation.md) for compiler evidence and the [interface specification](analog-synthesis-interface.md) for synthesis contracts. The [demo checklist](analog-demo-checklist.md) owns the daily schedule and December 15 decision gates.

## Starting point and critical path

| Status | Components |
|---|---|
| In the repository | Agent file tools, persistent sandbox, final JSON submission, host checks, score and feedback loop. PiKa AHF reader and local SPI/GPIO driver, remote Pi worker, SDS804X TCP/USBTMC transport and waveform driver. |
| Tested with mocks | PiKa programming sequence and cleanup, Pi worker requests and timeouts, scope acquisition and binary transport. Existing physical status evidence is from the modified vendor Pi loader. |
| External evidence only | COM on one upstream Windows build; API calls for chip/CAM creation, parameters, contacts and AHF export. |
| Missing | Proof of COM activation from WSL, verified CAM catalog and HAT profile, WSL compiler launcher, source validator, combined benchmark check and scoring, controlled acquisition limits, and the first measured authored-circuit loop. |

Full physical synthesis depends on a verified compiler, target-compatible AHF, a stable Pi session, and validated acquisition. The Pi and instruments can be qualified with an approved existing AHF. The harness, benchmark, and compiler wrapper can be tested with contract fixtures before a compiler or Pi is available. AD2 licensing remains unresolved and no usable independent compiler has been verified.

## Ownership and proposed files

| Owner | Deliverables |
|---|---|
| Developer A · instruments and benchmark | Scope and generator SCPI, validated waveform capture, Embedded Arena checks, mocks, scoring, AI automation, benchmark configuration, and evaluation. |
| Developer B · Raspberry Pi and FPAA | Own the computer-side SSH client, file transfer, remote commands, Pi setup, SPI/GPIO, AHF loading, and status verification. Qualify existing `fpaa/remote.py` and its worker on the bench. Deliver a documented Python interface and mock/status fixtures to A. Verify first light with an approved existing AHF. |
| Both | Freeze Pi and compiler contracts before implementing components. After initial independent bring-up, jointly investigate compiler alternatives, install and qualify AD2, implement COM automation and the compiler wrapper and fake backend, and validate AHF exports. Work together on final integration, physical experiments, debugging, and the full or reduced-scope demo. |

For the follow-on graph benchmark, both developers own the proposed verified CAM catalog, compiler mappings, graph and output validation, Windows adapter, wrapper, and compiler fixtures. B owns the board-side profile details. A owns capture and scoring, benchmark configuration, and harness tests. Keep the WSL launcher’s path translation and timeout recovery inside the compiler adapter. Verify the existing Docker sandbox and use the current LAN or USBTMC transport. B owns Pi client and worker compatibility work discovered during bench qualification.

## Daily milestones

Follow the [December 9–15 schedule](analog-demo-checklist.md#dependencies-and-daily-milestones) for both developers. The vendor expects to deliver AD2 on December 10. Use the December 11 compiler and bench evidence to select the demo track, December 12–13 for contingency, and December 14 for joint rehearsal.

## Independent tests and end-to-end acceptance

**Local compiler alone.** Run fixed JSON job fixtures directly in Windows and via WSL Python, without Docker, Pi or scope. Check that a valid graph, a changed parameter, and a changed connection reach the intended COM calls. Inspect a saved design or COM state as well as the returned AHF. Test unknown key, invalid parameter, connection failure, malformed input, timeout, cleanup and subsequent request. If export bytes vary between identical requests, compare recovered design/config behavior and record the variation. This stage needs neither a Pi nor an oscilloscope.

**WSL harness without instruments.** Use `unittest` with fake compiler subprocesses, temporary sandbox and iteration directories, Pi context fakes, and fabricated scope waveforms. Exercise duplicate keys, path escape, unknown CAM, request correlation mismatch, bad AHF/hash, stale output, nonfinite samples, trigger timeout, partial connection cleanup, score boundaries, and feedback propagation. Use the scripted CLI adapter for a deterministic two-iteration runner test. Use Linux subprocess fakes for response and timeout tests and the Win32 probe below for interop process cleanup. Independently run known-good AHF via WSL OpenSSH and capture over the selected scope route without waiting for the compiler. Verify actual Docker Desktop read/write and isolation with a scripted agent before using paid model calls. [Scripted CLI example](../examples/cli_smoke_gradient_flow.jsonl), [existing scope tests](../tests/test_sds804x.py), [existing remote tests](../tests/test_remote_pika.py).

**Follow-on authored-graph acceptance on physical devices.**

1. Start with the catalog and source schema in the sandbox. An agent writes a graph containing at least two connected CAMs and routes its output using the fixed wiring profile. Retain the submitted source and verify it contains the claimed graph.
2. Introduce a deliberate source or vendor compile error in a scripted trial. Verify agent-facing location/message and zero programming commands. Submit a corrected candidate and require a new request and verified AHF.
3. Program that AHF and capture a valid, stopped scope waveform while the remote Pi lock remains held. Verify frequency/amplitude ranges against baseline instrument observations and repeat acquisition to estimate bench variability.
4. Run the real model for multiple iterations. The model must see the physical metrics, edit the graph or parameters, and achieve lower absolute frequency error beyond the measured repeatability margin. Archive both waveform files. A higher score must trace to the newly measured output. If no run meets this condition by the deadline, report the working loop and the unmet improvement test separately.
5. Check fresh-run reproducibility, no stale result reuse after compiler failure, and cleanup after a bad trigger or disconnected session. Confirm the next approved candidate can run.

## Risks and fallback

| Risk | Detection and response |
|---|---|
| Wrong AD2 build, registration, bitness or hidden modal dialog | Probe together after software delivery and initial independent bring-up, both directly and through the WSL check launch context, with deadlines and visible logs. Pin the tested build and CAM library. Run under the logged-in licensed desktop account. |
| Compile succeeds but no output or wrong chip | Validate target, master clock, IO mode, address, and export compatibility. Program the actual graph and inspect the wired waveform. Compare with the vendor sample separately. |
| Resource or routing limits make the task infeasible | Prove two authored, physically distinct circuit variants within the pinned CAM/profile subset before committing target and tolerance. Return vendor diagnostics; leave design changes to the agent. |
| Overlong scope acquisition or misleading score | Cap samples before allocation, verify total readout bounds, measure repeated noise/variance, and use deterministic validity gates. |
| Vendor licensing or unpublished metadata | Review installed terms early. Use minimal verified metadata and an operator-installed licensed build, and keep vendor binaries, generated files with uncertain redistribution rights, and credentials local. |
| Local timeout, stale output or lost Pi Wi-Fi | Correlate request ID and digest, isolate jobs, and validate exact bytes before programming. Discard late outputs, clean up the Windows worker and let the next attempt start from a known board state. |

**If USB qualification stalls**, use LAN SCPI. If interop executable lookup fails, use the trusted Windows PowerShell path under `/mnt/c/Windows` and check WSL interop settings. If native COM succeeds but WSL-launched COM fails, run the same one-shot script manually from the licensed Windows desktop against the private job directory while investigating identity, bitness and dialogs. Report this as an operator-assisted result. If Docker Desktop integration is unavailable, diagnose the distro integration first. Do not run agent commands directly in WSL as a substitute for isolation.

**If COM automation itself fails**, keep the same request/result schema and use an operator-assisted compiler adapter. An operator opens a fresh AN231E04 design, implements the submitted modules, parameters and edges exactly, saves the source design for audit, and exports the matching primary AHF. Place the export and local receipt in that job directory with backend `operator-ad2`, circuit digest, and request ID. Verification, programming, acquisition, scoring, and model feedback remain the same. This can demonstrate physical iterative design by the deadline with human compilation. If fresh candidate export is unavailable, follow the [reduced-scope demo](analog-demo-checklist.md#blockers-and-fallback).

## Proof-of-concept runbook

Run from the Embedded Arena checkout in the actual WSL2 Ubuntu distro, with its Python environment active unless a command is marked Windows. Use only operator-owned test inputs and a bench-safe fixture. Record the WSL distro/kernel, Windows account and PowerShell bitness, AD2 and CAM build, Pi hostname and scope firmware with successful results.

| Test | Actual result in the investigation environment |
|---|---|
| Linux unit suite | **Passed** 54 tests, including mock SPI/GPIO, Pi SSH subprocess, TCP SCPI and USBTMC. |
| Linux config validation | **Passed** 23 configs with zero errors and 16 missing-asset warnings for existing benchmarks. Ran using an isolated temporary venv with the config import dependencies. |
| `run_host_command()` on Linux | **Passed** success and nonzero-child probes. A timed-out child returned failure and included its partial stdout as a byte representation. This establishes local subprocess behavior, not Win32 cleanup. |
| Runbook syntax and known AHF | **Passed** Bash syntax and embedded Python syntax checks for all nine Bash blocks. The existing parser decoded the bundled oscillator AHF to 445 bytes. PowerShell was unavailable for syntax or runtime checks. |
| WSL, Docker Desktop, COM, physical Pi and scope | **Unverified.** This is generic Linux with `/usr/bin/ssh`, no `wslpath`, `powershell.exe`, Docker CLI or SPI device. No bench endpoint was available for a real SSH or SCPI test. |

### A. WSL interop, paths and shared files

In Windows PowerShell, run `wsl -l -v` and confirm Ubuntu shows version 2. In WSL, run:

```bash
uname -r
command -v wslpath powershell.exe docker ssh
powershell.exe -NoProfile -NonInteractive -Command \
  '[Security.Principal.WindowsIdentity]::GetCurrent().Name; [Environment]::Is64BitProcess'
```

In Windows, create a compiler PoC directory under your account's `%LOCALAPPDATA%` and confirm its effective access in the Security tab or with `icacls`. In WSL, set the placeholder below to that directory. Use a path with spaces to test quoting.

```bash
export POC_ROOT='/mnt/c/Users/REPLACE/AppData/Local/EmbeddedArena Compiler'
test -d "$POC_ROOT"
export POC_JOB="$(mktemp -d "$POC_ROOT/job.XXXXXXXX")"
wslpath -w "$POC_JOB"
wslpath -u "$(wslpath -w "$POC_JOB")"
```

Save the following as `$POC_ROOT/roundtrip.ps1`. This script checks shared files and status independently of COM.

```powershell
param([string]$Job)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
try {
    $req = Get-Content -LiteralPath (Join-Path $Job 'request.json') -Raw -Encoding UTF8 |
        ConvertFrom-Json
    if ($req.fail) { throw 'intentional compiler diagnostic' }
    [IO.File]::WriteAllText((Join-Path $Job 'result.json'),
        (@{status='ok'; request_id=$req.request_id} | ConvertTo-Json -Compress), $utf8)
    exit 0
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 7
}
```

From WSL run a real Python subprocess with argument-vector dispatch. The nonzero test is a transport-wrapper probe. A handled production compiler rejection will instead write a structured receipt.

```bash
python - <<'PY'
import json, os, subprocess
from pathlib import Path

root, job = (Path(os.environ[k]) for k in ("POC_ROOT", "POC_JOB"))
def win(path):
    return subprocess.check_output(["wslpath", "-w", str(path)], text=True).strip()

args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
        win(root / "roundtrip.ps1"), win(job)]
for fail in (False, True):
    result_file = job / "result.json"
    result_file.unlink(missing_ok=True)
    (job / "request.json").write_text(
        json.dumps({"request_id": "roundtrip", "fail": fail}), encoding="utf-8")
    result = subprocess.run(args, cwd=job, capture_output=True, timeout=15)
    print(result.returncode, result.stdout, result.stderr)
    if fail:
        assert result.returncode == 7 and not result_file.exists()
        assert b"intentional compiler diagnostic" in result.stderr
    else:
        assert result.returncode == 0
        assert json.loads(result_file.read_text(encoding="utf-8")) == {
            "request_id": "roundtrip", "status": "ok"}
PY
```

### B. COM registration, CAM wiring and AHF export

Close operator AD2 documents before this probe. Save as `$POC_ROOT/probe-ad2.ps1`. Run the same script first from Windows PowerShell with a fresh Windows-form job path, then from WSL with a different fresh job directory. The `GainInv` example probes compiler operations and is **not** an oscillator fixture. Confirm CAM names and contacts from the installed sample or type information if the wiring operation fails. Do not program this probe export without a verified physical design.

```powershell
param([string]$Job)
$ErrorActionPreference = 'Stop'
$ad2 = $null
try {
    $progId = 'AnadigmDesigner2.Application'
    if (-not [Type]::GetTypeFromProgID($progId)) { throw "Missing COM registration: $progId" }
    $ad2 = New-Object -ComObject $progId
    $ad2.Document.OpenNew()
    $chip = $ad2.Workspace.Chips.Add(9, 'Probe')
    $first = $chip.Cams.Add('AnadigmApex\GainInv', [Type]::Missing, 8, 5)
    $second = $chip.Cams.Add('AnadigmApex\GainInv', [Type]::Missing, 15, 5)
    $first.Parameters('G').Value = 2
    $first.Contacts('Out').ConnectWire($second.Name + '\In')
    $second.Contacts('Out').ConnectWire('OutputCell1\In')
    $ad2.Document.SaveAs((Join-Path $Job 'probe.ad2'))
    $chip.WriteConfigData((Join-Path $Job 'design.ahf'), 0)
    if (-not (Test-Path -LiteralPath (Join-Path $Job 'design.ahf'))) {
        throw 'AD2 did not create the AHF'
    }
} catch {
    [Console]::Error.WriteLine($_.ToString())
    exit 8
} finally {
    if ($null -ne $ad2) { $ad2.Quit(0) }
}
```

```bash
export POC_COM_JOB="$(mktemp -d "$POC_ROOT/com.XXXXXXXX")"
timeout 60s powershell.exe -NoProfile -NonInteractive \
  -File "$(wslpath -w "$POC_ROOT/probe-ad2.ps1")" "$(wslpath -w "$POC_COM_JOB")"
# After successful exit only, run from the repository root.
PYTHONPATH=. python - "$POC_COM_JOB/design.ahf" <<'PY'
import sys
from embedded_arena.hardware.analog.fpaa import read_ahf
data = read_ahf(sys.argv[1])
assert len(data) <= 4096, len(data)
print("AHF accepted by reader:", len(data), "decoded bytes")
PY
```

Require a saved diagram with both wires and an accepted AHF. If activation fails in both contexts, check install/registration and run the confirmed 32-bit PowerShell if needed, typically `/mnt/c/Windows/SysWOW64/WindowsPowerShell/v1.0/powershell.exe` on x64 Windows. If it succeeds only under Windows, compare user, bitness and desktop/session behavior before changing the architecture. To test real COM error propagation, run a disposable copy of the script in a fresh job with the source contact changed to a deliberately invalid name. Require exit 8, a useful stderr diagnostic and no AHF. A timed-out probe requires Windows-side cleanup before repeating. [Pinned upstream API example](https://github.com/bshepp/fpaa-tools/blob/97e577eb93178f575cdc726abac4eaf4ca7564fd/docs/AD2_COM_AUTOMATION.md).

### C. Timeout and cleanup

Save as `$POC_ROOT/timeout.ps1`. This first simulates a blocked Windows worker without touching AD2.

```powershell
param([string]$Job)
(Get-Process -Id $PID).StartTime.ToUniversalTime().ToString('o') |
    Set-Content -LiteralPath (Join-Path $Job 'started.txt') -Encoding ASCII
$PID | Set-Content -LiteralPath (Join-Path $Job 'pid.txt') -Encoding ASCII
Start-Sleep -Seconds 120
```

```bash
export POC_WAIT_JOB="$(mktemp -d "$POC_ROOT/timeout.XXXXXXXX")"
python - <<'PY'
import os, subprocess
from pathlib import Path
root = Path(os.environ["POC_ROOT"])
job = Path(os.environ["POC_WAIT_JOB"])
def win(path):
    return subprocess.check_output(["wslpath", "-w", str(path)], text=True).strip()
try:
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                    win(root / "timeout.ps1"), win(job)],
                   cwd=job, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=10, check=True)
except subprocess.TimeoutExpired:
    print("WSL wait timed out; check the Windows PID before retrying")
else:
    raise SystemExit("expected a timeout")
PY
```

In native Windows PowerShell, substitute the printed Windows-form job directory from `wslpath -w "$POC_WAIT_JOB"`. Inspect and stop only the uniquely identified test process.

```powershell
$job = 'C:\Users\REPLACE\AppData\Local\EmbeddedArena Compiler\timeout.REPLACE'
$workerIdText = Get-Content -LiteralPath (Join-Path $job 'pid.txt')
$workerId = [int]$workerIdText
$started = (Get-Content -LiteralPath (Join-Path $job 'started.txt')).Trim()
$worker = Get-Process -Id $workerId -ErrorAction SilentlyContinue
if ($worker -and $worker.ProcessName -eq 'powershell' -and
    $worker.StartTime.ToUniversalTime().ToString('o') -eq $started) {
    $worker | Stop-Process
}
Get-Process -Id $workerId -ErrorAction SilentlyContinue
```

Then rerun the COM probe normally. For the COM-specific recovery gate, repeat with a **PoC-only** copy of the AD2 probe that records the same PID/start metadata before opening COM and sleeps after activation. Establish AD2 process ownership before the test, then verify whether AD2 survives the timeout or wrapper termination. Close any surviving owned AD2 instance from Windows, verify there was no accepted late AHF, and require successful export in a fresh job. A synthetic timeout alone cannot establish COM cleanup.

### D. Exercise the existing Docker sandbox and boundary

Enable Docker Desktop integration for the Ubuntu distro. Run the real repository sandbox with a disposable directory in the WSL filesystem. A successful test should see file roundtrip, only the loopback network interface, and none of the common host access paths.

```bash
docker info --format '{{.OSType}}'
PYTHONPATH=embedded_arena python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from sandbox.sandbox import Sandbox

with TemporaryDirectory(prefix="arena-poc-", dir=Path.home()) as work:
    box = Sandbox(sandbox_path=work, network_access=False)
    with box.open("from-host.txt", "w") as handle:
        handle.write("host")
    probe = (
        "test -z \"${WSL_INTEROP:-}\" && test -z \"${SSH_AUTH_SOCK:-}\" && "
        "test -z \"${OPENAI_API_KEY:-}\" && "
        "test ! -e /var/run/docker.sock && test ! -e /mnt/c && "
        "test ! -e /dev/bus/usb && ! command -v powershell.exe && "
        "test \"$(ls /sys/class/net)\" = lo && "
        "test \"$(cat from-host.txt)\" = host && printf sandbox > from-agent.txt"
    )
    stdout, stderr, code = box.run(["sh", "-ec", probe])
    assert code == 0, (stdout, stderr)
    assert Path(work, "from-agent.txt").read_text() == "sandbox"
    box.clean()
    assert not Path(work, "from-agent.txt").exists()
PY
```

This is a deployment smoke test. Review the configured mount and environment list as well, including that the private job root and provider credentials are absent.

### E. Pi SSH and scope capture

Developer B sets up and verifies the Pi worker as in [remote deployment](remote-pika.md), including known host key, authorized key, remapped SPI and lock permissions. Set a real SSH alias with Linux OpenSSH inside WSL. First test authentication independently of the worker.

```bash
export POC_PI='pika-pi'
export POC_PI_PY='/home/pika/.venv/bin/python'
/usr/bin/ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$POC_PI" 'uname -s'
PYTHONPATH=. python - <<'PY'
import os
from embedded_arena.hardware.analog.fpaa.remote import RemotePiKaController
with RemotePiKaController(os.environ["POC_PI"],
                         remote_python=os.environ["POC_PI_PY"]) as pi:
    print(pi.load_configuration("../pikapy/4osc.ahf"))
    print(pi.get_status())
    input("Keep this running during scope capture. Press Enter to release the Pi: ")
PY
```

Developer A uses a second WSL terminal with the same Python environment to set the instrument IP and use settings verified for the wired output. The example calls `*IDN?` and captures once. Run it twice while the Pi connection is open.

```bash
export POC_SCOPE_IP='REPLACE_WITH_SCOPE_IP'
PYTHONPATH=. python examples/check_sds804x.py "$POC_SCOPE_IP" \
  --channels 1 --volts-per-div 0.5 --seconds-per-div 0.00005 --trigger-level 0
```

For the optional USB route, connect the scope USB Device port with a data cable. In elevated Windows PowerShell, run `usbipd list`, then `usbipd bind --busid <BUSID>` for that scope. With WSL running, use Windows PowerShell to run `usbipd attach --wsl --busid <BUSID>`. In WSL, install `usbutils`, the distro libusb runtime and the repository's `.[usbtmc]` extra, then run:

```bash
lsusb
PYTHONPATH=. python examples/check_sds804x.py --list-usb
export POC_USB_RESOURCE='REPLACE_WITH_LISTED_USB_INSTR_RESOURCE'
PYTHONPATH=. python examples/check_sds804x.py --usb "$POC_USB_RESOURCE" \
  --channels 1 --volts-per-div 0.5 --seconds-per-div 0.00005 --trigger-level 0
```

For permission failures, verify the USB device node and Linux permissions in the actual WSL distro. For a visible but unclaimable interface, check whether another client or the kernel driver owns it. Keep the device off the agent container. Detach from Windows PowerShell with `usbipd detach --busid <BUSID>` when done. [Microsoft USB/IP setup](https://learn.microsoft.com/en-us/windows/wsl/connect-usb), [repository USBTMC setup](instrument-usbtmc.md).
