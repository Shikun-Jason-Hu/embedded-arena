# Analog synthesis interface specification

All interfaces in this document are **proposed** unless identified as existing. See the [investigation](analog-synthesis-investigation.md) for evidence and the [plan](analog-synthesis-implementation-plan.md) for ownership and gates.

```mermaid
flowchart LR
    subgraph PC["One physical Windows computer"]
      subgraph WSL["WSL2 Ubuntu"]
        Agent["Agent edits circuit.json in Docker sandbox"]
        Check["Trusted Embedded Arena check"]
        Agent -->|"final JSON with circuit_path"| Check
        Check -->|"score and diagnostic feedback"| Agent
      end
      COM["Native Windows PowerShell and AD2 COM"]
      Check <-->|"WSL interop and private /mnt/c job directory"| COM
    end
    Check <-->|"Linux OpenSSH over Wi-Fi"| Pi["Pi 5 SSH worker"]
    Pi -->|"SPI and GPIO"| FPAA["AN231E04"]
    FPAA -->|"wired analog output"| Scope["SDS804X"]
    Scope <-->|"LAN socket SCPI or USB/IP"| Check
```

The [December 15 demo interfaces](analog-demo-interface.md) define the fixed-topology milestone. These synthesis contracts also cover the follow-on authored-graph scope.

## 1. Submission and source

Final agent response is a flat object such as `{"circuit_path":"design/circuit.json"}`. Optional `notes` retains its existing runner meaning. `circuit_path` is a required sandbox-relative string, 1–240 characters, ending in `.json`. Resolve inside the sandbox, require a regular file, and read one bounded snapshot of at most 64 KiB. Reject Windows drive-qualified, drive-relative, UNC and device paths as well as absolute paths, escapes and links or junctions resolving outside the sandbox. Use forward slashes for agent paths and native resolved paths for host I/O. Use a single strict check `Input` with this field and a nested operator-supplied `analog_bench` field. Require the entire `analog_bench` key in YAML `checks[].params`. The existing runner excludes fixed keys from the agent union. Add a config test for this invariant. This also avoids the current split-model behavior in which merged YAML keys are passed to `Input`. [Runner input normalization](../embedded_arena/run.py), [path handling](../embedded_arena/checks/common.py).

### Netlist v1

| Field | Schema and semantics |
|---|---|
| `schema_version` | Integer literal `1`. |
| `modules` | Nonempty list with at most 32 entries. Each contains `id`, `type`, `parameters`, and optional `options` and `clocks` maps. Limits here are parser bounds. The installed CAM resource limits still apply. |
| `modules[].id` | Case-sensitive identifier matching `^[A-Za-z][A-Za-z0-9_]{0,31}$`. Unique across the design. Windows adapter verifies its own instance naming and routes by a trusted ID-to-instance map. |
| `modules[].type` | Exact key from the pinned CAM catalog, mapped by the compiler to a vendor library entry. |
| `modules[].parameters` | Object mapping catalog parameter names to finite JSON numbers in the units in the catalog. Required values and inclusive bounds are catalog-defined. |
| `modules[].options` | Optional map from catalog option names to supported enum labels. Omitted values use explicitly documented catalog defaults. |
| `modules[].clocks` | Optional map from named CAM clock input to a clock alias in the fixed board profile. Required bindings and any defaults are documented per CAM. |
| `connections` | List of 1–64 directed edges `{"from": endpoint, "to": endpoint}`. A CAM endpoint is `{"module":"id","port":"contact"}`. An IO endpoint is `{"io":"profile_alias"}`. The two endpoint shapes are disjoint. |

Reject duplicate JSON keys, unknown fields, unknown CAMs, invalid values, invalid or disabled contacts, duplicate wires and multiple drivers of a sink. Enforce the catalog's fan-out and profile IO rules. Permit feedback cycles when supported by the verified catalog and hardware profile. Require the designated measured output sink to be wired and enforce the benchmark's structural requirement of at least two connected CAM instances on a path feeding that sink. The catalog publishes contact directions, parameter bounds and units, option combinations, legal clocks, defaults, and any required phase constraints. The profile publishes usable IO aliases and clocks and fixes the physical pin mapping, chip selection and master clock. Vendor resource, routing and design-rule outcomes stay in the compile stage. Record which checks are available in the installed COM build. Use a task that the tested CAM subset demonstrably supports.

The CAM catalog and board profile are versioned, host-owned data keyed by `catalog_id` and `profile_id`. Provide an agent-readable copy. They contain capabilities, never a task target or a circuit chosen for the agent. The compiler applies the submitted graph verbatim and may place its CAMs for the vendor tool. It does not add signal-processing modules, compute design parameters, or repair wiring. Archive the graph as received and report applicable defaults or vendor adjustments explicitly.

```python
def validate_candidate(source: bytes, *, catalog: CamCatalog,
                       profile: BoardProfile) -> CircuitV1: ...

def check(state: RunState, input: Input) -> CheckResult: ...
```

Both developers verify the compiler's CAM mapping and graph validation. B supplies board-side mapping details. A owns the sandbox boundary, check, and benchmark artifacts. Both agree on the catalog, schema and job fixtures before implementation.

## 2. Local compiler job

After initial independent bring-up, both developers work on AD2 installation, licensing, COM automation, the PowerShell adapter, WSL Python wrapper, fake backend, and AHF export validation. Vendor-side work depends on software access and licensing. Both review job fixtures and investigate compiler alternatives. The host creates one unique job directory under an operator-configured Windows-volume root, for example `/mnt/c/Users/<bench-user>/AppData/Local/EmbeddedArena/compiler-jobs`. The Windows DACL must restrict access to the bench account and authorized administrators. Linux mode bits on a Windows mount alone are insufficient. Keep the root and trusted script outside the sandbox bind mount, and keep the checkout and sandbox on the WSL Linux filesystem.

Use `wslpath -w` on the resolved script and job paths. With Windows interop enabled, dispatch an argument vector equivalent to `[powershell_exe, "-NoProfile", "-NonInteractive", "-File", script_win, job_win]` using `shell=False`, with the process working directory on the Windows volume. Pin the executable and script in host settings. The Windows script accepts only the positional job directory and uses fixed filenames underneath it. Candidate input is JSON data. Known catalog entries map to COM operations. The script consumes no candidate-provided command, path or arbitrary COM member. Do not rely on Windows PATH forwarding for correctness. [WSL interop](https://learn.microsoft.com/en-us/windows/wsl/interop), [Windows-mounted filesystem permissions](https://learn.microsoft.com/en-us/windows/wsl/file-permissions).

```python
class Compiler(Protocol):
    def compile(self, request: CompileRequestV1, *,
                job_dir: Path, timeout_s: float) -> CompileResponseV1: ...

def verify_and_store_ahf(request: CompileRequestV1,
                         response: CompileResponseV1, *,
                         job_dir: Path, iteration_dir: Path) -> Path: ...
```

| Job file | Exact fields |
|---|---|
| `request.json` | `schema_version: 1`, `request_id: UUID string`, `target: "AN231E04"`, `catalog_id: str`, `profile_id: str`, `circuit_sha256: str`, `circuit: CircuitV1`. Compute the digest on the host from normalized UTF-8 JSON with sorted keys, compact separators, ASCII escaping and nonfinite values disabled. Retain the original source digest separately. |
| `result.json` | `schema_version: 1`, `request_id: UUID string`, `circuit_sha256: str`, `status: "ok" \| "rejected" \| "error"`, `compiler: {backend: str, build: str}`, `elapsed_ms: int`, `diagnostics: list[Diagnostic]`. Backend is `ad2-com` or `operator-ad2`. Echo the request ID and circuit digest. |
| Success only | Required result field `artifact: {format: "an231e04-primary-ahf", filename: "design.ahf", sha256: str, byte_count: int}` and actual file `design.ahf` in the job directory. Hash and count cover the original AHF bytes, including line endings. |
| Failure | Omit `artifact` and include an error diagnostic. Use `rejected` for an invalid design or compiler routing/resource rejection, and `error` for compiler/environment failure. |
| Diagnostic | `stage: "validate" \| "compile" \| "program" \| "capture" \| "score"`, `code: str`, `severity: "warning" \| "error"`, `message: str`, optional JSON Pointer `path: str` and optional `vendor_code: str`. Limit to 16 diagnostics and 512 characters per message. |

Use explicit UTF-8 without BOM for JSON job files on both sides, including Windows PowerShell 5.1, and enforce a 128 KiB limit per JSON file. Emit the final result only after the export is complete. Use lowercase 64-digit digests. Close file handles before native rename or cleanup. A process that emits a normal receipt exits zero, including handled rejections. Treat nonzero exit, malformed or oversized result, request mismatch, and missing or malformed artifact as subprocess or contract failures. Write bounded stdout/stderr logs separately. Start with a 60-second operator-fixed compile deadline. Serialize COM jobs, create a fresh design, and call `Quit(0)` in cleanup. On timeout report `compiler_timeout`, discard the attempt, and gate further compile jobs until Windows-side recovery confirms the compiler is idle. Record the PowerShell PID and start time at job startup in a private `process.json` containing `pid: int` and UTC ISO-8601 `started_utc: str`. A WSL subprocess timeout bounds the wait and does not prove Win32 or COM cleanup. Kill only a verified job-owned process, with operator recovery if ownership of the COM instance is unclear. Discard incomplete or late job output. [PowerShell COM API](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/new-object?view=powershell-5.1), [AD2 example](https://github.com/bshepp/fpaa-tools/blob/97e577eb93178f575cdc726abac4eaf4ca7564fd/docs/AD2_COM_AUTOMATION.md).

### AHF acceptance

Read only the fixed `design.ahf` job output, require a regular file within the job directory, cap it at 16 KiB and validate byte count and digest. Use `read_ahf()` and enforce the decoded limit of 4,096 bytes. The Windows adapter exports a single selected chip's primary configuration. Test the frame and address/load-order compatibility with the physical HAT before enabling the benchmark. The existing parser only establishes basic format. Atomically publish accepted bytes as the iteration's `design.ahf` and use that path for the existing Pi upload. The agent supplies only the circuit graph. [AHF parser](../embedded_arena/hardware/analog/fpaa/ahf.py).

## 3. FPAA, acquisition and scoring

Developer B owns the Pi/FPAA subsystem, including the computer-side SSH client, file transfer, and remote command execution. Developer A owns the oscilloscope, function generator, acquisition, scoring and check. Reuse the existing Python APIs through a check-owned context, and use B’s [Pi handoff and fake](remote-pika.md#developer-handoff) for development without Pi access.

```python
# Existing device methods used by the proposed check
RemotePiKaController.load_configuration(self, path: str | Path) -> PiKaStatus
RemotePiKaController.get_status(self) -> PiKaStatus
SDS804XDriver.read_waveforms(self, channels: Iterable[int], *,
                            trigger_timeout: float = 10.0) -> dict[int, Waveform]

# Proposed bench and scorer entry points
def program_and_capture(ahf_path: Path, *,
                        bench: BenchSettings) -> AnalogCaptureV1: ...

def evaluate_capture(capture: AnalogCaptureV1, *,
                     objective: OscillatorObjectiveV1) -> EvaluationV1: ...
```

Both device classes already support context managers. Configure the Pi host or SSH alias and remote Python path in WSL under the bench user. Use Linux OpenSSH so the controller’s existing POSIX pipe deadlines work. B verifies the worker and protocol on the physical bench and owns any needed fixes. Verify scope identity and configure the selected channel, coupling, volts/div, offset, timebase and edge trigger before connecting the Pi, since Pi connection asserts reset. Use exactly one operator-configured transport. For LAN use `scope_host` and `scope_port` (default 5025). For USB use `scope_usb_resource` with the existing Linux `@py` backend after attaching the scope’s USB Device connection to WSL with usbipd-win. Verify discovery and binary acquisition. USB is available to the WSL host check only. Reserve the scope for this run, hold the Pi context through waveform readout, and record raw `cfgflg_b`, `activate` and `err_b`. Require `err_b` high and any separately fixture-verified status levels. Program, allow the fixed settling interval, arm a single scope capture, read its stopped record, and release both contexts. An SSH programming timeout indicates uncertain board state. End the attempt and require a fresh known state before continuing. [Remote PiKa](../embedded_arena/hardware/analog/fpaa/remote.py), [scope acquisition](../embedded_arena/hardware/analog/sds804x.py).

V1 scores one scope channel. Record the common capture ID if diagnostic channels are subsequently enabled. Validate preamble sample count against an operator cap **before allocation**. Add an optional caller-supplied driver limit if needed, preserving standalone defaults. Bound trigger wait and I/O separately, and check a total readout deadline between blocks with per-operation timeouts bounded by remaining time. Select the initial limit and scope settings at first light. Validate equal-length finite time and voltage arrays, strictly increasing timestamps, positive sample interval, capture length and reliable cycle count. Preserve the scope timestamp origin. Establish amplitude, timebase, loading, clipping and adequate sampling on the bench before scoring.

| Record | Required fields and units |
|---|---|
| `AnalogCaptureV1` | `acquisition_id: str`, `channel: int` in 1–4, `sample_interval_s: float`, `sample_count: int`, `time_s: float64[N]`, `voltage_v: float64[N]`, `fpaa_status: {cfgflg_b: bool, activate: bool, err_b: bool}`. |
| `OscillatorObjectiveV1` | Operator-fixed `target_frequency_hz > 0`, `pass_relative_error` and `zero_score_relative_error` with `0 < pass_relative_error < zero_score_relative_error`, permitted `min_vpp_v` and `max_vpp_v`, and validity gates for clipping, minimum cycles, sampling and safe scope settings. Set the target inside the demonstrated range of the catalog and fixture. |
| `EvaluationV1` | `valid: bool`, `passed: bool`, `score: float` in [0,1], `metrics: {frequency_hz, peak_to_peak_v, rms_ac_v, mean_v, relative_frequency_error}` with each field finite or null when unavailable, and `diagnostics: list[Diagnostic]`. |

Estimate frequency from interpolated same-direction crossings of the mean-removed waveform with a fixed hysteresis and minimum-cycle rule. Reject unreliable estimates and captures outside objective validity gates. Derive all metrics from the same stored waveform. For valid captures let `e = abs(frequency_hz - target_frequency_hz) / target_frequency_hz`. Score `max(0, 1 - e / zero_score_relative_error)`, and pass when `e <= pass_relative_error`. Invalid attempts receive zero. Positive scores outside the pass tolerance still give the agent useful progress. Use `CheckResult(success=passed, score=score, score_unit="normalized", feedback=...)` for evaluations. Test zero, boundary, and out-of-band cases. Keep the objective inaccessible to compiler mapping logic while publishing it to the model in the task instructions.

## 4. Errors, artifacts and agent feedback

Write the following in the run's existing `trial_<i>/iter_<j>/` directory. Only publish files associated with the current compile request.

- `circuit.json` and `design.ahf` preserve source and compiled provenance. The latter exists only if accepted. Retain the structured compile receipt alongside bounded operator logs.
- `waveform.npz` stores numeric arrays `time_s` and `voltage_v`. Publish on completed capture, including valid capture with out-of-tolerance frequency.
- `iter_result.json` gets an `analog_synthesis` object with `schema_version: 1`, request ID when assigned, raw source digest when available, catalog/profile IDs, compiler build/backend when available, AHF digest when accepted, status, stage timings in seconds, evaluation when available, diagnostic list, and relative artifact paths. Preserve the runner's check summaries and other keys.
- `CheckResult.feedback` contains up to 2,000 characters of actionable diagnostics or measurement summary, including stage, located source field, measured values and target error. An optional generated PNG can be returned through `feedback_image_paths`. Raw arrays stay in host artifacts. Operator logs carry deeper diagnostics, with private paths and credentials omitted from agent feedback.

| Class of failure | Handling |
|---|---|
| Invalid submission, vendor rejection, no valid waveform or out-of-tolerance result | Return actionable feedback, with codes such as `unknown_contact`, `resource_exhausted`, `trigger_timeout` or `frequency_out_of_tolerance`. Failed stages short-circuit later stages. Scope timeout can arise from absent signal or a bench fault, so report the observed failure. |
| Transient infrastructure or protocol failure | Use a failed check with `score_unit="infrastructure_error"`, stage-specific code and sanitized message. Mark as unevaluated in the artifacts and exclude from claims about the circuit's measured performance. A failed compile never reuses a prior AHF. |
| Missing deployment config, dependencies, registration or wrong hardware identity | Raise existing `ExperimentSetupError` for operator action. The runner records and aborts the run. |

The check owns the measurement and score. Compiler diagnostics, note text and sandbox files never supply measurement values. [Check result schema](../embedded_arena/schemas.py), [runner error handling](../embedded_arena/run.py), [existing hardware rules](safety.md).
