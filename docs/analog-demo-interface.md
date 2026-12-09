# Shared oscillator demo interfaces

This contract supersedes the general [analog synthesis interface](analog-synthesis-interface.md) for this demo. All example circuit values, bench measurements, bounds and targets below are **illustrative test data**. They do not identify an oscillator vendor CAM or establish a physical operating range.

## Ownership and handoff

Agree on the compiler request/receipt and Pi contracts before implementation. B owns computer-side SSH, AHF transfer, remote command execution, and the Pi/FPAA worker. A owns instruments, acquisition, scoring, and the Embedded Arena check. Use the existing [Python Pi handoff](remote-pika.md#developer-handoff) and B's matching local fake to develop without Pi access. Keep the Pi session open during capture and record the raw status with the acquisition ID.

After initial independent bring-up, both developers work on AD2 installation, licensing, COM automation, the host wrapper, fake backend, and AHF export validation. Both investigate compiler alternatives and review real and mock receipt fixtures. The vendor expects to deliver AD2 on December 10. The known-AHF fallback records that file's own digest and physical capture provenance. Mock results stay in the scripted feedback demo.

## Candidate and profile

The agent returns `{"circuit_path":"circuit.json"}` in the existing final JSON format. Optional runner `notes` may describe edits. The host seeds only the buggy file. Both modules and wires below are mandatory and ordered exactly as shown. Only the two numeric values may change. Type and contact strings in candidate JSON are **demo aliases**. They are never passed through as COM member or contact names.

```json
{
  "schema_version": 1,
  "modules": [
    {"id": "osc", "type": "DEMO_OSCILLATOR", "params": {"frequency_setting": 80}},
    {"id": "amp", "type": "DEMO_AMPLIFIER", "params": {"gain_setting": 1.25}}
  ],
  "connections": [
    {"from": "osc.out", "to": "amp.in"},
    {"from": "amp.out", "to": "output.in"}
  ]
}
```

Require canonical POSIX relative path components, a `.json` suffix, and a bounded regular file inside the resolved sandbox root. Reject duplicate keys, extra fields, booleans as numbers, numeric strings, NaN/Inf and values outside the trusted profile. Parsed parameter values retain JSON int/float representation. Cap candidate source at 8 KiB. The same structural and parameter restrictions apply when the Windows script is exercised independently.

One host-owned `data/analog/oscillator-demo-profile.json` replaces separate catalog and profile files. It is loaded by the WSL check and copied byte-for-byte to the private job as profile.json and passed by its trusted Windows path to the script. Acceptance requires a verified profile, with exact fields below. Identifiers and contact strings come from the installed AD2 build. Each released profile revision has a new `profile_id`. The profile contains capabilities and scoring settings, with reference parameter values held separately.

| Field | Type and semantics |
|---|---|
| `schema_version`, `profile_id`, `verified` | Integer 1, nonempty revision string, boolean. Physical mode requires `verified: true`. |
| `ad2` | `{build, chip_type, chip_name, master_clock_hz, clock_bindings, osc, amp, output}`. Build and chip name are strings. Chip type is the confirmed AN231E04 enum (upstream reports 9). Master clock is a finite positive number. `clock_bindings` is an array of `{cam_id, cam_clock, chip_clock}` strings. Resolve the actual vendor clock APIs in bring-up and encode any fixed additional clock or IO operations in the restricted script for this profile. |
| `ad2.osc`, `ad2.amp` | `{library_key, parameter, units, min, max, in_contact, out_contact}`. Strings except finite numeric inclusive bounds and `in_contact: null` for the oscillator. Units describe the actual value passed to COM. |
| `ad2.output` | `{cell, input_contact, wiring}` strings. `wiring` records chip/pin, reference and probe arrangement for the operator. The Windows script applies any verified fixed output mode. |
| `scope` | `{idn_model, channel, coupling, volts_per_div, offset_v, seconds_per_div, trigger_level_v, trigger_slope, io_timeout_s, trigger_timeout_s, settle_s, max_samples, min_cycles, min_samples_per_cycle, min_signal_vpp_v, safe_min_v, safe_max_v, frequency_min_hz, frequency_max_hz}`. Model and enum values are strings, channel is integer 1, sample and cycle limits are positive integers, remaining settings are finite numbers. Bounds cover both buggy and reference signals. |
| `objective` | `{target_frequency_hz, target_vpp_v, frequency_tolerance_hz, vpp_tolerance_v, frequency_zero_error_hz, vpp_zero_error_v}`, all finite positive numbers. Zero-score error scales exceed pass tolerances. |

Bench endpoints and executable/filesystem locations use operator environment variables from the [runbook](analog-demo-runbook.md). The objective and scope settings are read in WSL. The PowerShell script uses only the mapping and bounds needed to apply the candidate. It must not use the target values.

## Compiler job files

One fresh directory per invocation on a private Windows volume, outside the sandbox. Translate absolute paths with `wslpath -w`. Use strict UTF-8 without BOM, compact canonical JSON for the circuit digest (Python `json.dumps(circuit, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)` encoded as UTF-8), and SHA-256 lowercase hex. The request digest is computed by WSL and echoed by Windows. Windows independently validates identity, shape and permitted values before COM. No filenames or vendor operations originate in candidate JSON. The compiler reads `request.json` and writes `result.json` and, on success, `design.ahf`.

### Complete illustrative request.json

```json
{
  "schema_version": 1,
  "request_id": "d5431161-e6e7-4663-b7ac-44726d74a7f3",
  "profile_id": "osc-demo-illustrative-v1",
  "target": "AN231E04",
  "circuit_sha256": "fa1f1fb7afb5d75aed7c8ee2f24d7c1e48ca9fb779bfc6dbe805bb3c8757fe79",
  "circuit": {
    "schema_version": 1,
    "modules": [
      {"id": "osc", "type": "DEMO_OSCILLATOR", "params": {"frequency_setting": 80}},
      {"id": "amp", "type": "DEMO_AMPLIFIER", "params": {"gain_setting": 1.25}}
    ],
    "connections": [
      {"from": "osc.out", "to": "amp.in"},
      {"from": "amp.out", "to": "output.in"}
    ]
  }
}
```

### Complete mock result.json

The unit-test fake copies the bundled reference `../pikapy/4osc.ahf` into the test job directory as `design.ahf` if that sibling repository is present. For portable tests use an in-memory parser fixture patterned on the existing Pi tests, and compute count and hash from the actual bytes. The example below matches the current bundled AHF bytes, which are **unrelated to the illustrative two-CAM design**. Its `mock` backend is rejected by the physical launcher before opening either device. Unit tests may inject it only into a test path with mocked Pi, scope and artifact provenance. The physical YAML has no test flag or backend override.

```json
{
  "schema_version": 1,
  "request_id": "d5431161-e6e7-4663-b7ac-44726d74a7f3",
  "circuit_sha256": "fa1f1fb7afb5d75aed7c8ee2f24d7c1e48ca9fb779bfc6dbe805bb3c8757fe79",
  "profile_id": "osc-demo-illustrative-v1",
  "status": "ok",
  "backend": "mock",
  "build": "test-only",
  "diagnostics": [],
  "artifact": {
    "format": "an231e04-primary-ahf",
    "filename": "design.ahf",
    "byte_count": 1780,
    "sha256": "fb4bbde707004230f1f03980a7e4a1ec016cb7059b99622b458eed229a31c9d2"
  }
}
```

For an actual successful receipt the schema is identical with `backend: "ad2-com"`, a verified build, and artifact metadata computed from that attempt. For an offline operator fallback label records `operator-ad2` and keep them outside automated benchmark evidence. Compile failure receipts omit the artifact. Example:

```json
{
  "schema_version": 1,
  "request_id": "d5431161-e6e7-4663-b7ac-44726d74a7f3",
  "circuit_sha256": "fa1f1fb7afb5d75aed7c8ee2f24d7c1e48ca9fb779bfc6dbe805bb3c8757fe79",
  "profile_id": "osc-demo-illustrative-v1",
  "status": "rejected",
  "backend": "ad2-com",
  "build": "ILLUSTRATIVE_BUILD",
  "diagnostics": [
    {"code": "route_rejected", "message": "Vendor rejected oscillator-to-amplifier route", "path": "/connections/0"}
  ]
}
```

`status` is `ok`, `rejected` (candidate), or `error` (COM/deployment). Diagnostics are bounded to eight entries, each with a stable code, up to 512 characters of sanitized message and optional JSON Pointer `path`. Exit zero after a complete receipt and normal COM cleanup, including handled rejection; a nonzero exit is an infrastructure error. Use the fixed AHF name, read at most 16 KiB, validate length and digest, then use `read_ahf` and enforce 4,096 decoded bytes. Result JSON is limited to 16 KiB. Compare request ID, digest, profile ID and compiler build. Before physical programming reject any unrecognized receipt, partial output, stale digest, timeout or mock backend. Normal COM cleanup must finish before WSL accepts any export. [Existing parser](../embedded_arena/hardware/analog/fpaa/ahf.py).

## Waveform, metrics and feedback

The driver returns the existing `Waveform(time, voltage, channel, sample_interval, acquisition_id)`. Arrays are 1D float64 and equal length. Archive both as `time_s` and `voltage_v` in `waveform.npz`. Use numeric arrays only. Keep timestamps and sample interval in seconds, volts at the probe-corrected scope plane, and raw Pi status bits. For a completed capture write the following entry in the runner's `iter_result.json` under `analog_demo`. Missing stages and unavailable data use null or empty diagnostics as appropriate. An optional measurement reason is null for valid captures.

```json
{
  "schema_version": 1,
  "evidence": "mock",
  "stage": "score",
  "status": "evaluated",
  "request_id": "d5431161-e6e7-4663-b7ac-44726d74a7f3",
  "circuit_sha256": "fa1f1fb7afb5d75aed7c8ee2f24d7c1e48ca9fb779bfc6dbe805bb3c8757fe79",
  "profile_id": "osc-demo-illustrative-v1",
  "fpaa_status": {"cfgflg_b": true, "activate": true, "err_b": true},
  "capture": {"acquisition_id": "test-1", "channel": 1, "sample_interval_s": 0.000001, "sample_count": 1000},
  "measurement": {"valid": true, "frequency_hz": 80000.0, "vpp_v": 0.6, "frequency_error_hz": 20000.0, "vpp_error_v": 0.4, "score": 0.6, "passed": false},
  "diagnostics": [],
  "artifacts": {"source": "circuit.json", "compile_receipt": "compile-result.json", "ahf": null, "waveform": "waveform.npz"}
}
```

The example score uses mock targets 100000 Hz and 1.0 V, zero-error scales 50000 Hz and 1.0 V, and narrower pass bands. In production, `evidence` is `physical` only after a validated real compile and completed real capture. Before capture use `none`. Use signed residuals in feedback for direction, and absolute error fields in measurement JSON. For invalid waveforms set unavailable metrics and residuals to null. For an infrastructure fault use `status: "unevaluated"` and no measurement. Store compiler logs and artifacts on the WSL host outside the sandbox.

```json
{
  "success": false,
  "score": 0.6,
  "score_unit": "normalized",
  "feedback": "[MOCK] Frequency 80000 Hz (-20000 Hz from target); Vpp 0.600 V (-0.400 V from target). Both metrics are outside tolerance.",
  "feedback_image_paths": []
}
```

Real feedback uses measured values from the archived waveform and lists both targets and tolerances. On rejection it identifies the stage and relevant source path, then states the observed compiler or bench issue. Keep model-facing feedback below 2,000 characters and omit credentials and host paths. Unit tests label synthetic outputs visibly. They do not report successful physical debugging.
