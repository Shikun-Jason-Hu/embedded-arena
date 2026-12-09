# File-by-file implementation specification

This is a build plan. No production files listed below have been added in this planning pass. Use [design and existing API inventory](analog-demo-design.md), [data contracts](analog-demo-interface.md), [runbook](analog-demo-runbook.md), and [owners and gates](analog-demo-checklist.md) together.

## Proposed repository structure

```text
scripts/windows/compile_an231e04.ps1                 new, joint
data/analog/oscillator-demo-profile.json              new, joint (A scope fields, B board fields)
data/analog/oscillator-demo-buggy.json                new, A
data/analog/oscillator-demo-reference.json            new, A, host-only
embedded_arena/hardware/analog/compiler.py           new, joint
embedded_arena/hardware/analog/sds804x.py             existing, A
embedded_arena/checks/analog_synthesis.py             new, A
configs/benchmarks/analog/pika/oscillator/hil.yaml    new, A
tests/test_analog_demo_compiler.py                    new, joint
tests/test_analog_demo_check.py                       new, A
tests/test_sds804x.py                                 existing, A
.env.example                                         existing, A
```

Keep the single PowerShell entry point and WSL compiler module because the interop lifecycle is independently testable. Put candidate validation, scope setup, capture scoring and evidence in the one demo check. A separate `circuit.py`, `capture.py`, CAM catalog, compile check and tool registration would add indirection for two parameters and two fixed wires. One profile and two source fixtures suffice. Put AI instructions in YAML and generate the scripted responses from those source fixtures for the smoke run. Use the existing runner, schemas, tool registry, AHF reader, and measurement helpers. B owns any SSH client or worker changes needed to pass physical verification.

## Shared · vendor compiler and AHF export

After initial independent bring-up, both developers handle AD2 installation, licensing, COM, and AHF export validation. The vendor expects to deliver the software on December 10.

### `scripts/windows/compile_an231e04.ps1` (new)

**Dependency and runtime.** Native Windows PowerShell under the registered AD2 account with the verified CAM library. Uses built-in PowerShell and .NET JSON, IO, hashing, COM and process APIs. The parent passes Windows-form job and profile paths. No networking or extra packages.

**Only required entry point**

```powershell
param(
    [Parameter(Mandatory, Position=0)][string]$JobDirectory,
    [Parameter(Mandatory, Position=1)][string]$ProfilePath
)
```

Use a single script body. Called by `compile_circuit` or the operator. Read only the fixed `request.json` inside the job directory and the supplied trusted profile. Check regular files, bounded sizes, request shape, target and profile ID, module IDs/types, exact wires, numeric types and the finite allowed parameter bounds before activating COM. Record the wrapper PID and start time in `process.json` before calling COM. Use UTF-8 without BOM. Create a fresh document. Use the locally verified methods corresponding to `New-Object -ComObject AnadigmDesigner2.Application`, `Document.OpenNew()`, `Workspace.Chips.Add(9, ...)`, and two `Cams.Add` calls. Assign each submitted value to its profile-listed `Parameters(...).Value`. Set only the verified fixed options, clock and IO configuration. Wire the two contacts using the created instances and the verified native contact strings. Export the selected chip only via `WriteConfigData(path, 0)`. If the Designer can silently coerce a value, read back and report an adjustment as a rejection for this demo until its implications are verified. Never clamp or infer a setting.

Classify a known candidate-dependent vendor error as `rejected` and a license, activation, configuration, or unknown COM failure as `error`. Capture a bounded diagnostic with its current source path and applicable COM code. Use `finally` to quit the created COM instance without saving unintended changes, keeping the original diagnostic if cleanup also fails. Return a failure or nonzero exit if cleanup cannot be confirmed. After normal cleanup, write the receipt through a sibling temporary file and rename in the job directory. Successful receipt includes actual byte count and SHA-256. An optional per-job AD2 document is useful during bring-up and should be kept only under the private root. Example invocation, failure probes and timeout checks are in the [runbook](analog-demo-runbook.md).

**Tests and completion.** Run standalone Windows tests for both profiles/fixtures, wrong profile ID, changed route, out-of-range value, export failure and following successful job. Both inspect the saved reference graph and validate both exports on the bench. A captures waveforms while B operates the Pi. Verify identical submitted values reach COM and one parameter change reaches the corresponding CAM. Show no old output or surviving owned process is used on timeout. The script is complete once direct Windows and WSL-launched jobs produce verified AHF and repeatably clean up.

## Joint profile and Developer A benchmark fixtures

B supplies board, clock, and IO details. Both verify the compiler-side CAM mapping. A owns scope settings, benchmark fixtures, and qualification measurements. Both approve the profile after a joint bench check.

### `data/analog/oscillator-demo-profile.json` (new)

Data only. No imports or functions. Follow the [profile contract](analog-demo-interface.md#candidate-and-profile). Both verify vendor keys, settings, and units. B verifies physical IO, clock, and board parameter ranges. A fills scope setup, safe waveform bounds and scorer parameters from calibration results. WSL reads the file for validation; PowerShell uses the trusted AD2 mapping. A missing, invalid or unverified profile raises a setup error before hardware. Unit tests build an illustrative profile in memory and test bad ranges and objective consistency. Example use is `ANALOG_DEMO_PROFILE="$PWD/data/analog/oscillator-demo-profile.json"`. Complete once revision, Designer build and verified physical fixture values match the acceptance record.

### `data/analog/oscillator-demo-buggy.json` and `data/analog/oscillator-demo-reference.json` (new)

Data only. Use identical structure and change the two finite values. Both depend on the verified profile. The first file is copied into the sandbox as `circuit.json`. The second is the operator control for independent and scripted tests and is never seeded. Invalid fixtures fail validation; a buggy fixture must compile and produce a valid but out-of-tolerance capture. Test identical fixed graph, legal inputs, distinct values, real AHF exports and repeatable out-of-band versus in-band measurements. The [runbook](analog-demo-runbook.md) shows direct compiler and fixture submission commands.

## Shared · WSL compiler boundary and fake backend

### `embedded_arena/hardware/analog/compiler.py` (new)

Imports standard `json`, `hashlib`, `os`, `fcntl`, `subprocess`, `tempfile`, `pathlib.Path`, `uuid.uuid4`, `dataclasses.dataclass`, and `typing.Any` as needed. Reuse `fpaa.ahf.read_ahf`, `fpaa.exceptions.AHFError` and `fpaa.transport.MAX_TRANSFER_BYTES`. No imports from the check or runner. Reuse the existing subprocess argument-vector approach while retaining numeric return code and explicit recovery state. Host launcher takes only validated data and trusted paths.

```python
@dataclass(frozen=True)
class CompiledAHF:
    path: Path                 # verified WSL iteration path
    receipt: dict[str, Any]    # matched real receipt, no raw logs

@dataclass
class CompileFailure(Exception):
    code: str
    message: str
    candidate_error: bool = False
    receipt: dict[str, Any] | None = None

def make_request(circuit: dict[str, Any], *, profile_id: str) -> dict[str, Any]: ...
def windows_path(path: Path) -> str: ...
def verify_export(job_dir: Path, request: dict[str, Any], *,
                  expected_build: str) -> tuple[dict[str, Any], bytes]: ...
def compile_circuit(request: dict[str, Any], *, job_root: Path, script: Path,
                    profile_path: Path, powershell: Path, expected_build: str,
                    destination: Path, timeout_s: float = 60.0) -> CompiledAHF: ...
```

| Function and caller | Processing, result and failure | Example and required test |
|---|---|---|
| `make_request`, called by `check` and operator smoke | Canonicalize validated circuit using the interface serialization, compute digest and new UUID, return request dict with target and profile ID. Reject nonfinite or unserializable data with `ValueError`. | `make_request(circuit, profile_id=profile["profile_id"])`. Test deterministic digest, new IDs on retries, changed value changes digest. |
| `windows_path`, called by `compile_circuit` | Resolve an existing trusted path and pass it as a separate argument to `wslpath -w` with a short subprocess timeout. Return a nonempty absolute drive path. Map failure to `CompileFailure("interop_path", ...)`. Keep interop diagnostics out of candidate feedback. | `windows_path(job_dir)`. Patch subprocess to prove spaces stay in one argument. Test nonexistent path, invalid output and timeout. |
| `verify_export`, called only after compiler process exits normally | Read at most 16 KiB receipt, enforce shape and digest/ID/profile/build match. Require `backend == "ad2-com"`. Map valid rejection to candidate `CompileFailure` and valid error to infrastructure `CompileFailure` with receipt. For success check fixed name, regular file inside job and bounded bytes, length and SHA-256; call `read_ahf` and enforce SPI cap. Return matched receipt and exact ASCII bytes. Map malformed, stale, oversized or alternate backend data to infrastructure failure. | `verify_export(job, req, expected_build=build)`. Test successful parser fixture, rejection and diagnostic propagation, mock backend rejection, stale ID, mismatched digest/profile/build, missing/changed bytes, escaping symlink, invalid frame and oversized artifact. |
| `compile_circuit`, called by `check` and operator standalone smoke | Resolve trusted paths; acquire POSIX file lock for the one compiler; refuse an outstanding recovery marker. Make a fresh private job, write the request, copy the validated trusted profile there as profile.json, translate the script/job/copied-profile paths, then set recovery marker before starting PowerShell. Run `[str(powershell), "-NoProfile", "-NonInteractive", "-File", script_win, job_win, profile_win]` with `shell=False`, cwd job, stdin disabled, and logs redirected to private files. Run with a deadline. Publish only verified raw bytes atomically at the iteration destination and return `CompiledAHF`. Preserve bounded diagnostic evidence. Keep recovery marker and job identity after timeout, ambiguous child exit or failed COM cleanup; a valid receipt after normal closure permits clearing it, including handled candidate rejection. Keep a failed or timed-out job out of future requests. Operator verifies Windows process identity and clean AD2 before clearing a stale marker. | `compile_circuit(req, job_root=root, script=script, profile_path=profile_path, powershell=ps, expected_build=build, destination=iter_dir/"design.ahf")`. Mock subprocess/wslpath for success/rejection/timeout/malformed receipt and shell argument checks. Assert no publication on failure and no second invocation with a recovery marker. Test cleanup after normal completion. |

Both developers implement a test-only fake backend with agreed success, rejection, stale-receipt, and timeout fixtures. Both developers review fixtures and validation. The physical check rejects mock receipts.

Put the persistent `compiler.lock` and `recovery-required.json` in the operator-private WSL state directory `$XDG_STATE_HOME/embedded-arena/analog-demo` (default `~/.local/state/embedded-arena/analog-demo`). Keep only cross-OS files on the Windows volume. Marker records job path, request ID and observed Windows PID/start identity if available. `subprocess.run(timeout=...)` bounds the launcher wait; use file redirection so pipe EOF from a surviving Windows process cannot hold log collection. Do not claim that killing the WSL process kills COM. Setup and recovery commands live in the runbook. No generic compiler abstraction or service.

## Developer B · Pi client, worker and first light

B owns `embedded_arena/hardware/analog/fpaa/` and the remote controller tests for this effort. Verify the existing client and worker from the computer through OpenSSH, including remote execution, exact-byte AHF transfer, SPI/GPIO, status, timeouts, and lock cleanup. Implement any gaps needed for the agreed contract. Deliver the [Python handoff](remote-pika.md#developer-handoff) and a local fake or contract fixture to A before A connects the benchmark to the physical bench. Demonstrate first light with an approved existing AHF.

## Developer A · HIL check and acquisition

### `embedded_arena/checks/analog_synthesis.py` (new)

Follow existing check imports `from schemas import CheckResult, RunState, StrictBaseModel`, `from checks.common import existing_file`, and the harness's existing setup exception import convention. Use Pydantic fields, standard pathlib, json, hashlib, os, time, dataclasses or typing as needed, NumPy, and the packaged compiler, PiKa, scope and measurement modules. Models may use typed dicts or nested strict Pydantic models for the fixed profile fields; no catalog abstraction is needed. Driver timeouts and scoped context cleanup already exist.

```python
class Input(StrictBaseModel):
    circuit_path: str
    demo_profile: str          # fixed through checks[].params, repo-relative

def load_profile(path: Path) -> dict[str, Any]: ...
def read_candidate(state: RunState, relative_path: str,
                   profile: dict[str, Any]) -> tuple[bytes, dict[str, Any]]: ...
def program_and_capture(ahf: Path, *, profile: dict[str, Any], pi_host: str,
                        remote_python: str, scope_host: str | None,
                        usb_resource: str | None) -> tuple[PiKaStatus, Waveform]: ...
def evaluate_waveform(waveform: Waveform, *, profile: dict[str, Any]) -> dict[str, Any]: ...
def save_evidence(iter_dir: Path, *, record: dict[str, Any],
                  source: bytes | None = None, waveform: Waveform | None = None,
                  receipt: dict[str, Any] | None = None) -> None: ...
def check(state: RunState, input: Input) -> CheckResult: ...
```

| Function and caller | Processing, result and failure | Example and required test |
|---|---|---|
| `load_profile`, called by `check` and operator smoke | Load trusted repository profile, validate types, `verified`, version, chip/channel constants, finite inclusive ranges, legal scope enums, safe headroom, positive timing/limits and tolerance ordering. Reject a profile mismatch or incomplete calibration with `ExperimentSetupError`. Bench endpoint variables are resolved separately in `check`. | `load_profile(repo_root / input.demo_profile)`. Test missing fields, unverified build, inverted ranges, inconsistent objective, and valid test profile. |
| `read_candidate`, called by `check` | Check relative `.json` path, resolve and require bounded regular file via `existing_file` and a single snapshot. Decode strict UTF-8. Reject duplicate keys through `object_pairs_hook`, and nonfinite constants via `parse_constant`. Compare the exact fixed topology and complete field set from the contract. Check finite numeric type and profile bounds for each setting. Return original bytes and parsed object. Raise `ValueError` with JSON Pointer or problem path on rejection. | `raw, circuit = read_candidate(state, "circuit.json", profile)`. Test seed, both inclusive edges, paths outside workspace, FIFO or symlink escape, duplicate/unknown fields, altered wire, unsupported type, bool, NaN, and over-limit read. |
| `program_and_capture`, called by `check` | Use exactly one scope transport. Open `SDS804XDriver`, check `identify()` against model, apply CH1 settings and edge trigger. Open `RemotePiKaController` only after scope setup. Call `load_configuration`, require `err_b`, retain raw status and keep the Pi context open across settle sleep and `read_waveform`. Use configured sample cap. Return status and waveform. Both contexts close on all paths. Let setup identity errors abort, preserve Pi/SCPI exception classes and label failure stage in feedback. Never auto-retry an uncertain Pi programming timeout. | `program_and_capture(ahf, profile=profile, pi_host=alias, remote_python=python_path, scope_host=scope_ip, usb_resource=None)`. Patch both classes and sleep; assert scope before Pi, single capture inside Pi context, no capture on failure and both closures on timeout. |
| `evaluate_waveform`, called by `check` | Validate 1D matched finite arrays and CH1, count, uniform positive `dt` (compare per-step timestamps and reported interval within a small fixed numerical tolerance), safe voltage envelope and minimum Vpp. Reuse `calculate_peak_to_peak` and `calculate_frequency`. Validate estimated frequency inside the calibrated band, captured duration spans the minimum cycles, sample rate gives minimum samples/cycle and bin width `1/(N*dt)` is at most half the pass frequency tolerance. Return the measurement dict, validity reason when applicable via an accompanying `reason` key (null for valid), and scores as defined in the design. Flat, clipped, short or unsupported records are invalid, with unavailable fields null. The supported waveform is a verified periodic fixture with a dominant fundamental, not any arbitrary AC signal. | `evaluate_waveform(waveform, profile=profile)`. Test synthetic coherent sinusoid with DC offset, known Vpp/frequency, tolerance boundaries, independent one-metric failures, flat/empty/NaN/jitter/clipped and coarse FFT records. Cross-check real measurements with scope at bring-up. |
| `save_evidence`, called by `check` | Create the host iteration dir, write available `circuit.json`, `compile-result.json` and `waveform.npz`, then merge the record into `iter_result.json` under `analog_demo` using a same-directory atomic replacement. Use only finite JSON numbers or null. Preserve other existing keys. Keep AHF publication in compiler. Raise `OSError` on write failure rather than returning a score with missing evidence. | `save_evidence(iter_dir, record=record, source=raw, waveform=waveform, receipt=compiled.receipt)`. Test paths/content, numeric-only arrays with `np.load(allow_pickle=False)`, absent artifacts on failed stages and existing summary preservation. |
| `check`, called by existing `run_checks` | Resolve operator env and fixed profile; use `state.metadata["output_dir"]` plus trial/iteration. Validate source, call `make_request` and `compile_circuit`, then program, capture, score and persist via functions above. Snapshot early failure with stage and compiler diagnostics. Map candidate and invalid capture failures to zero with diagnostic feedback, transient failure to `infrastructure_error`, and deployment errors to `ExperimentSetupError`. Return compact `CheckResult` with measured metrics and target deltas. Mark physical only for actual compiled capture. Default optional image list empty. | `check(state, Input(circuit_path="circuit.json", demo_profile="data/analog/oscillator-demo-profile.json"))`. Test that invalid/failed compilation never enters any hardware context; test a success and cleanup with fakes and distinct iteration records. Verify diagnostics show up in the next model prompt. |

Use stage names `validate`, `compile`, `program`, `capture`, `score` and `evidence` as appropriate. For distinguishing program and capture errors, use existing FPAA and SCPI error types at their respective boundaries. Scope initialization and identity failures caused by incorrect deployment should be reported as setup faults when unambiguous. Keep physical evidence marked `none` on incomplete capture. To test check orchestration, replace the compiler call and **both device classes** together and write under a temporary output path; the physical provenance gate lives at the actual compiler boundary. Do not add a public mock mode.

### `embedded_arena/hardware/analog/sds804x.py` (existing)

A adds a narrowly scoped optional `max_samples` keyword. Existing defaults remain. Internally, pass the validated limit to the existing preamble/readout path and reject before allocation or fetching data blocks. Use the existing `SCPIError` for an oversized instrument record, and `ValueError` for invalid operator arguments. No new imports needed. Existing trigger and I/O deadlines remain separate; with fixed depth and max_samples, qualify worst-case readout on the bench. Do not describe the trigger timeout as a wall-clock limit on the whole capture.

```python
def read_waveform(self, channel: int, *, trigger_timeout: float = 10.0,
                  max_samples: int | None = None) -> Waveform: ...
def read_waveforms(self, channels: Iterable[int], *, trigger_timeout: float = 10.0,
                   max_samples: int | None = None) -> dict[int, Waveform]: ...
def _fetch_waveform(self, channel: int, capture_id: str, *,
                    max_samples: int | None = None) -> Waveform: ...
```

Caller is `program_and_capture`; example `scope.read_waveform(1, max_samples=profile["scope"]["max_samples"])`. `read_waveforms` still rejects duplicates and triggers once. `_fetch_waveform` still decodes and scales the same record if admissible. Test one record exactly at cap, over cap with no data read, invalid caps including bool, and existing uncapped caller behavior. Complete after the existing suite and a real bounded capture pass.

## Config, environment and tests

A owns benchmark configuration and integration tests. Both developers own compiler tests and provide the relevant settings for the shared operator environment.

| File | Contents, dependencies, usage and done condition |
|---|---|
| `configs/benchmarks/analog/pika/oscillator/hil.yaml` (new) | Data only, following the runner's current `task`, `checks`, `environment` shape. One `analog_synthesis.py` check with `feedback: true` and fixed `params.demo_profile: data/analog/oscillator-demo-profile.json`. Inherit `empty.yaml` and set `network: false`; keep sandbox read/write and code for local parameter arithmetic. Seed only buggy file. Set 1 trial, 3 attempts, 8 calls and task instructions with verified units, bounds, targets and unchanged seed first. Example full CLI in runbook. Validate YAML, fixed keys excluded from agent inputs, reference absent, exact seed, script uses two iterations when explicitly overridden. |
| `.env.example` (existing) | Comments and blank placeholders only for operator settings in runbook. No imports or functions. Document exactly one scope transport. Check all variable names match the runtime. |
| `tests/test_analog_demo_compiler.py` (new) | `unittest`, `unittest.mock`, pathlib/json/tempfile/hashlib and compiler module. Add `CompilerTests(unittest.TestCase)` cases for each compiler function in the table. Use trusted request/receipt in a temporary job plus parser fixture, and an instrument-free fake subprocess. Test backend rejection before any physical operation. Run via unittest discovery. |
| `tests/test_analog_demo_check.py` (new) | `unittest`, mock, NumPy, tempfile, Waveform, PiKaStatus, CLIAdapter and check. Add `DemoCheckTests(unittest.TestCase)` cases for each check function above, numerical error cases, mock provenance and a two-iteration script with feedback using existing iteration calls. Fake compilation and both devices only in tests. Artifacts must be temporary; test must prove invalid candidate or compile failure cannot touch hardware. |
| `tests/test_sds804x.py` (existing) | Reuse `descriptor`, `block`, `FragmentedResponse` and injected socket. Add `test_rejects_capture_over_sample_limit(self) -> None` and `test_accepts_capture_at_sample_limit(self) -> None` plus invalid-cap coverage. Assert oversize never queries data. Complete when the full suite passes and unchanged callers are covered. |

See the [checklist](analog-demo-checklist.md) for dependencies and physical acceptance gates.

### HIL YAML shape

Use this skeleton after replacing the task instruction placeholder with the verified units, ranges, targets and prompt from the design. The operator's profile is a host input. Only the buggy candidate goes in `environment.files`.

```yaml
task:
  name: Oscillator and amplifier debugging
  instructions: "REPLACE_WITH_VERIFIED_DEMO_PROMPT"
  iterations: 3
  trials: 1
  max_tool_calls: 8
checks:
  - name: analog_synthesis.py
    feedback: true
    params:
      demo_profile: data/analog/oscillator-demo-profile.json
environment:
  _base_: empty.yaml
  permissions:
    network: false
  files:
    - src: data/analog/oscillator-demo-buggy.json
      dst: circuit.json
```
