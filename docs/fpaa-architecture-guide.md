# Embedded Arena FPAA architecture and demonstration guide

This guide follows branch `fpaa-native-integration` at `4e35eb1`. Source links and line numbers refer to that revision. Paths are relative to the repository root. Experiment paths refer to local archives on the demonstration machine. The commands below are for the operator to run when ready.

**The central idea** is to give an AI agent a circuit it can edit and a physical measurement it cannot choose. GPT-5.4 changes two numbers in a JSON circuit. Trusted software compiles the design, programs an AN231E04, measures its analog output and returns a score. The agent sees the measured errors on its next attempt.

The saved native run `run.XVWh12HZ` passed on iteration three. The final waveform measured **100.000 kHz and 2.5677 Vpp**, with a normalized score of **0.989236**. The scope's native CH1 measurements agreed at the displayed precision. This is an example of one completed experiment. A new inference can choose different settings or exhaust its budget.

## Navigation

- [Launch and setup](#launch-and-setup)
- [System boundaries](#system-boundaries)
- [Original Arena and project contributions](#original-arena-and-project-contributions)
- [Execution walkthrough](#execution-walkthrough)
- [One iteration in detail](#one-iteration-in-detail)
- [Circuit and compiler](#circuit-and-compiler)
- [SSH and physical programming](#ssh-and-physical-programming)
- [Oscilloscope acquisition](#oscilloscope-acquisition)
- [Measurement and scoring](#measurement-and-scoring)
- [Feedback and experiment records](#feedback-and-experiment-records)
- [Resource lifetime and cleanup](#resource-lifetime-and-cleanup)
- [Recorded experiments](#recorded-experiments)
- [Source navigation](#source-navigation)
- [Tests and limitations](#tests-and-limitations)
- [Presentation scripts](#presentation-scripts)
- [Questions to prepare for](#questions-to-prepare-for)

## Launch and setup

### Recommended live command

```bash
cd ~/project/embedded-arena-fpaa
bash scripts/run_fpaa_demo.sh
```

This starts one paid trial on real hardware, allows up to five physical iterations and holds a passing waveform until Ctrl+C. One iteration may consume multiple API requests.

### Configuration verification

```bash
cd ~/project/embedded-arena-fpaa
bash scripts/run_fpaa_demo.sh --check-config
```

**This configures the physical scope.** It loads the benchmark, checks the original seed and offline sandbox configuration, validates the profile, checks local compiler paths and the recovery marker, requires a Pi host setting, identifies the instrument and verifies settings. It returns before model construction, compilation, SSH programming or a trial. It cannot establish that a future API request, Windows COM session, Pi connection or programming operation will succeed.

### Direct standard Arena command

```bash
cd ~/project/embedded-arena-fpaa
source .venv/bin/activate
embedded-arena run \
  configs/benchmarks/analog/pika/oscillator/hil.yaml \
  --llm openai/gpt-5.4 --reasoning low \
  --trials 1 --iterations 5 \
  --stop-on-pass --hold-on-pass --snapshot-sandbox \
  --output-name fpaa-physical-openai
```

This is an alternative live launch. Use one launch method per demonstration. For unattended operation omit `--hold-on-pass`. Direct execution uses Arena's normal output paths and may reject an existing nonempty directory. Preserve previous results by choosing a fresh output name.

[`scripts/run_fpaa_demo.sh` lines 1–47](../scripts/run_fpaa_demo.sh#L1) selects the local virtual environment when available, sets a default 120-second LLM timeout, enables unbuffered output and uses private file permissions. On WSL it can temporarily change the group of an already attached USB device matching `f4ec:1017` to `plugdev`. Its exit trap attempts to restore the original group if the device node still matches. It does not attach USB devices to WSL.

For a trial it creates a unique `run.XXXXXXXX` directory, copies ten setup files, adds `--output-dir "$dir/results" --sandbox-path "$dir/sandbox"` and pipes combined output through `tee` to `terminal.log`. The logging subprocess ignores SIGINT so the controller can report cleanup. No external Python launcher or runtime replacement of benchmark functions is needed.

### Machine configuration

See [`.env.example`](../.env.example#L22). Keep credentials off screen. The runner uses `load_dotenv()`. The profile defines the circuit, capture and scoring settings. Machine-specific paths and endpoints belong in the environment.

| Variable | Meaning |
|---|---|
| `OPENAI_API_KEY` | Host-side authentication for the OpenAI adapter |
| `OPENAI_BASE_URL` | Optional endpoint override |
| `LLM_TIMEOUT_SECONDS` | Optional provider timeout |
| `ANALOG_DEMO_PS` | WSL-visible path to Windows PowerShell |
| `ANALOG_DEMO_SCRIPT` | WSL-visible path to the deployed AD2 compiler script |
| `ANALOG_DEMO_JOB_ROOT` | Existing shared compiler job directory accessible from Windows |
| `ANALOG_DEMO_PI` | SSH alias or user and host |
| `ANALOG_DEMO_PI_PYTHON` | Interpreter on the Pi with the worker installed, default `python3` |
| `ANALOG_DEMO_SCOPE_USB` | VISA USB instrument resource |
| `ANALOG_DEMO_SCOPE_HOST` | Alternative LAN endpoint. Configure exactly one scope transport |

Before a live trial, check the physical 1× probe switch, shared ground, J10 output connection, CH1 and USB attachment. Confirm Docker, the Python environment, AD2, SSH key authentication and known host keys are ready. Avoid competing board controllers or active AD2 designs. Run the preflight and keep the historical result available for explanation if the live setup fails.

## System boundaries

```mermaid
flowchart TB
    subgraph Cloud["Model provider"]
        GPT["GPT-5.4"]
    end
    subgraph Machine["Demonstration computer"]
        subgraph Host["WSL2 Linux host — trusted Python process"]
            Shell["run_fpaa_demo.sh"] --> CLI["cli.main"] --> R["run.py"]
            Config["Benchmark YAML and profile"] --> R
            R <--> Adapter["OpenAIAdapter"]
            R <--> Tools["Sandbox tool registry"]
            Tools <--> Files["Trial workspace: circuit.json and notes"]
            R -->|Validated submission| Check["analog_synthesis.check"]
            Files -->|Candidate bytes| Check
            Check <--> Compiler["compiler.py"]
            Check <--> Acq["acquisition.capture"]
            Acq <--> PiClient["RemotePiKaController"]
            Acq <--> SD["SDS804XDriver"]
            Check --> Signal["measurements.py and evaluate_waveform"]
            Signal -->|CheckResult| R
            R --> Logs["Logs, snapshots and summary"]
            Acq --> Logs
            Check --> Logs
        end
        subgraph Container["Docker — command execution only"]
            Cmd["RUN_COMMAND in /app, network disabled"]
        end
        subgraph Win["Windows host"]
            PS["compile_an231e04.ps1"] <-->|COM| AD["AnadigmDesigner2"]
        end
    end
    subgraph Pi["Raspberry Pi"]
        Worker["remote._serve and board lock"] --> Driver["PiKaDriver"]
        Driver --> Transport["spidev and RPi.GPIO"]
    end
    subgraph Bench["Laboratory"]
        Chip["PiKa AN231E04"] -->|J10 analog voltage| Scope["Siglent SDS804X HD CH1"]
    end
    Adapter <-->|HTTPS JSON| GPT
    Tools <-->|Docker CLI| Cmd
    Files <-->|Bind mount| Cmd
    Compiler <-->|PowerShell subprocess, JSON job, AHF| PS
    PiClient <-->|SSH, newline JSON and Base64| Worker
    Transport <-->|SPI and GPIO status| Chip
    SD <-->|SCPI over USBTMC or LAN| Scope
```

The Windows machine hosts both AD2 and WSL2. Linux provides the Arena process, Bash, Python, Docker integration, SSH and instrument transport. Windows provides the vendor COM application. The Pi provides physical access to SPI and GPIO. The instrument measures a real single-ended voltage relative to ground. The model provider receives prompts and tool results over the host's connection.

The agent's network restriction applies to its environment. Host-side API, SSH and instrument communication remain available. Controlled file tools access the trial workspace directly through `Sandbox.open()`. Only command execution uses a Docker container. The model does not receive an instrument-control tool, an arbitrary Windows compiler command or direct access to the board driver.

## Original Arena and project contributions

The initial release `70cbb4e` supplied the CLI, configuration loader, dynamic checks, provider adapters, sandbox, tools, schema validation, experiment loop, feedback, logging and checkpoint infrastructure. The FPAA project added an analog circuit representation, vendor compiler bridge, Pi programming stack, scope transport and decoding, physical evaluator and experiment evidence.

[`embedded_arena/run.py`](../embedded_arena/run.py#L1302) is an **existing Arena file**. The integration extends it with optional check preflight, `--check-config`, `--stop-on-pass`, `--hold-on-pass` and an experiment-level resource stack. It keeps hardware details behind the check interface.

| Benchmark | YAML and evaluation structure |
|---|---|
| ESP32 thermal | [`configs/benchmarks/thermal/esp32/room/hil.yaml` 106–188](../configs/benchmarks/thermal/esp32/room/hil.yaml#L106) selects `compile_esp32.py`, `flash_esp32.py` and `measure_esp32.py` for firmware and physical thermal evaluation |
| MAX78000 power | [`configs/benchmarks/power/max78000/peak-current/hil.yaml` 86–164](../configs/benchmarks/power/max78000/peak-current/hil.yaml#L86) selects `compile_max78000.py`, `flash_max78000.py` and `measure_max78000.py` for firmware and physical current evaluation |
| PiKa oscillator | [`configs/benchmarks/analog/pika/oscillator/hil.yaml` 1–36](../configs/benchmarks/analog/pika/oscillator/hil.yaml#L1) selects `analog_synthesis.py` for the complete analog transaction |

The FPAA check owns compilation, programming and measurement together because releasing the Pi session between programming and measurement can change clock and reset conditions. The separate modules still isolate compiler, board and scope responsibilities. A multi-check implementation would need a shared session lifetime across checks.

Relative to its parent `9089cde`, native integration commit `4e35eb1` added `embedded_arena/hardware/analog/acquisition.py`, `scripts/run_fpaa_demo.sh` and `tests/test_fpaa_native.py`. It updated `.env.example`, the oscillator YAML and profile, `docs/experiments.md`, `embedded_arena/run.py`, `embedded_arena/checks/analog_synthesis.py` and the analog `compiler.py`, `sds804x.py` and `fpaa/remote.py`. Other FPAA modules already existed on the earlier project branch. Earlier external scripts patched evaluation behavior at runtime. The present launcher delegates the work to repository modules.

## Execution walkthrough

1. [`pyproject.toml` 31–32](../pyproject.toml#L31) registers `embedded-arena = "embedded_arena.cli:main"`. [`cli.main()` 8–15](../embedded_arena/cli.py#L8) dispatches `run` to `run.main()`. [`run.py` 1589–1672](../embedded_arena/run.py#L1589) parses arguments and calls `run_experiment(parse_args())`.
2. [`run_experiment()` 1302–1307](../embedded_arena/run.py#L1302) opens the outer `ExitStack`. `_run_experiment()` loads the environment, resolves configuration and applies CLI overrides for trial and iteration counts. [`load_config()` 102–172](../embedded_arena/run.py#L102) uses YAML loading, base merging and schema validation. The task requests one trial, five iterations and a tool-call budget of eight per iteration.
3. [`load_checks()` and `load_check_module()` 179–198](../embedded_arena/run.py#L179) turn `checks[].name` into `SRC_DIR / "checks" / check_name`. Python creates a module spec with `importlib.util.spec_from_file_location()`, instantiates it with `module_from_spec()` and executes it with `spec.loader.exec_module()`. Arena requires `Input` and `check`. Trusted benchmark YAML selects executable host code.
4. [`_run_experiment()` 1318–1334](../embedded_arena/run.py#L1318) checks hold compatibility, calls optional `preflight(config, item.params)` and returns for configuration-only mode. [`analog_synthesis.preflight()` 66–97](../embedded_arena/checks/analog_synthesis.py#L66) checks the sandbox, profile, compiler paths, Pi host variable and physical scope.
5. [`build_llm()` 201–207](../embedded_arena/run.py#L201) splits `openai/gpt-5.4` at the first slash, imports `llms.openai` and calls `build("gpt-5.4", reasoning="low")`. [`OpenAIAdapter.complete()` 42–57](../embedded_arena/llms/openai.py#L42) normally selects `_complete_responses()` for this model. The adapter supports a chat compatibility override. It sends authenticated JSON with instructions, input, tool schemas and reasoning effort through `requests.post`. The default base URL is `https://api.openai.com/v1`. `LLMResponse` normalizes text, tool calls and usage.
6. [`prepare_sandbox()` 1228–1240](../embedded_arena/run.py#L1228) stages only the configured seed as `circuit.json`. [`configs/environments/empty.yaml`](../configs/environments/empty.yaml#L1) permits file reading, writing and code execution with network disabled. The workspace persists across iterations of this trial. `RunState` carries the configuration, sandbox, trial and iteration indices and metadata.
7. [`build_iteration_messages()` 650–758](../embedded_arena/run.py#L650) combines task instructions, the expected submission schema, workspace information and previous results. `system_prompt()`, `check_input_instructions()`, `summarize_prior_iterations()` and `build_next_action_requirements()` provide the relevant context.
8. [`run_single_iteration()` 854–1078](../embedded_arena/run.py#L854) calls `llm.complete()`, dispatches requested tools through `load_tool_registry()`, returns tool output to the model and requests a final answer. The tool budget limits continued tool use. The runner can request a corrected final answer after validation errors. An iteration is a candidate evaluation, not a single HTTP request.
9. [`extract_json_object()` and `normalize_final_inputs()` 279–379](../embedded_arena/run.py#L279) parse the final answer, reject unknown fields, merge fixed YAML parameters and validate the check's Pydantic input. Optional notes can accompany a submission. The agent supplies `{"circuit_path":"circuit.json"}`. YAML supplies `demo_profile` and takes precedence.
10. [`run_checks()` 1116–1205](../embedded_arena/run.py#L1116) supports dependencies and optional split `Input`/`YAMLInput` checks. This check uses the single-input path, `check_input = module.Input(**final_inputs[name])` followed by `module.check(state, check_input)`.
11. [`analog_synthesis.check()` 250 onward](../embedded_arena/checks/analog_synthesis.py#L250) loads the trusted profile, reads the candidate, saves evidence, enforces the unchanged first candidate, compiles, captures and evaluates. It prints the candidate, native and derived measurements, score and status, then returns `CheckResult`.
12. [`run.py` 1536–1586](../embedded_arena/run.py#L1536) merges check summaries into the iteration record, captures optional sandbox snapshots and saves the checkpoint. With `--stop-on-pass`, a nonempty check list must have every `success` true before the loop breaks. Otherwise the next iteration receives the updated trial history. The runner publishes the experiment summary before normal presentation waiting.


## One iteration in detail

The first physical iteration submits the seed unchanged. The edit branch below illustrates a later iteration. Arrows crossing the Windows and Pi boundaries represent subprocess or SSH communication. `present()` is a context manager whose work spans the check return and summary publication.

```mermaid
sequenceDiagram
    autonumber
    participant R as run._run_experiment
    participant L as OpenAIAdapter
    participant G as GPT-5.4
    participant T as Sandbox tools
    participant B as analog_synthesis
    participant C as compiler
    participant W as Windows PowerShell and AD2
    participant A as acquisition
    participant P as RemotePiKaController
    participant D as Pi worker and driver
    participant F as FPAA
    participant S as SDS804XDriver
    participant O as Siglent

    R->>R: build_iteration_messages()
    R->>R: run_single_iteration()
    loop Model requests a tool or submits an answer
        R->>L: complete(messages, tools)
        L->>G: HTTPS request
        G-->>L: Tool calls or final text
        L-->>R: LLMResponse
        opt Tool call
            R->>T: READ_FILE, WRITE_FILE or RUN_COMMAND
            T-->>R: Result for next complete()
        end
    end
    R->>R: extract_json_object() and normalize_final_inputs()
    R->>R: run_checks()
    R->>B: check(state, check_input)
    B->>B: load_profile(), read_candidate(), save_evidence()
    B->>B: _compile()
    B->>C: make_request() and compile_circuit()
    C->>W: request.json and profile via PowerShell
    W->>W: Add CAMs, read back Fo and G, connect, WriteConfigData()
    W-->>C: result.json and design.ahf
    C->>C: verify_export()
    C-->>B: CompiledAHF
    B->>A: capture(sessions, compiled.path, settings)
    A->>S: configured_scope() opens driver and verifies settings
    S->>O: SCPI setup and readback
    O-->>S: Instrument identity and channel settings
    A->>P: connect() via context entry
    P->>D: SSH remote --serve
    D->>D: _serve() acquires lock and opens PiKaDriver
    A->>P: load_configuration(ahf)
    P->>D: load with Base64 AHF
    D->>D: _load_remote(), read_ahf(), reset()
    D->>F: GPIO and SPI xfer2()
    F-->>D: GPIO status
    D-->>P: JSON status
    P-->>A: PiKaStatus
    A->>A: require_active() and settle 1 s
    A->>S: run_continuous()
    S->>O: AUTO
    A->>A: Wait 5 s
    A->>S: read_waveform() calls read_waveforms()
    S->>O: SING and poll STOP
    F-->>O: Physical voltage at CH1
    S->>O: WAV:PRE? and WAV:DATA?
    O-->>S: Descriptor and sample blocks
    S->>S: _fetch_waveform() uses _decode_preamble()
    S-->>A: Waveform
    A->>A: Save samples and descriptor
    A->>S: stopped_measurements()
    loop Bounded retries while stopped
        S->>O: Query FREQ and PKPK
        O-->>S: Native readings or unavailable
    end
    S-->>A: Native metrics and attempt count
    A-->>B: wave, data, scope, pi
    B->>B: evaluate_waveform() and save_evidence()
    alt Passing with presentation enabled
        B->>B: Transfer sessions.pop_all() to outer stack
        B->>A: Enter present() and resume AUTO
    else Release after measurement
        B->>P: close() through local ExitStack
        P->>D: close and release board lock
        B->>S: close()
    end
    B-->>R: CheckResult
    R->>R: Save iteration, snapshot and checkpoint
    alt Continue trial
        R->>R: build_iteration_messages() with feedback
    else Trial finished
        R->>R: Write summary.json and exit experiment stack
        opt Retained presentation
            R->>A: Resume present() after yield
            A->>P: Poll get_status() until Ctrl+C
            R->>P: Exit retained controller context
            P->>D: Release SPI, GPIO and lock
            R->>S: Close instrument connection
        end
    end
```

### What the model can do

[`tools/sandbox.py` 4–153](../embedded_arena/tools/sandbox.py#L4) exposes `READ_FILE`, `WRITE_FILE` and `RUN_COMMAND` under these permissions. `read_file()` and `write_file()` call `state.sandbox.open()`. `format_run_command()` calls `Sandbox.run()`. Web search and downloading are disabled. A representative normalized tool request is:

```json
{"name":"READ_FILE","arguments":{"path":"circuit.json"}}
```

`WRITE_FILE` takes `path` and `text`, where `text` contains the complete serialized circuit. `RUN_COMMAND` takes `cmd` as an argument list. [`Sandbox.run()` 205–242](../embedded_arena/sandbox/sandbox.py#L205) uses a disposable container with the workspace mounted at `/app`, the host user's UID and GID, dropped capabilities, no new privileges, process and resource limits and disabled network. These restrictions reduce exposure. They do not constitute a general proof of sandbox security.

The normalized check input in the native run was:

```json
{
  "analog_synthesis.py": {
    "circuit_path": "circuit.json",
    "demo_profile": "data/analog/oscillator-demo-profile.json"
  }
}
```

The path identifies the actual candidate file. The final answer contains no model-supplied score, frequency measurement or compiler artifact.

## Circuit and compiler

### Candidate format and constraints

[`data/analog/oscillator-demo-buggy.json`](../data/analog/oscillator-demo-buggy.json#L1) contains the initial design.

```json
{
  "schema_version": 1,
  "modules": [
    {"id":"osc","type":"DEMO_OSCILLATOR","params":{"frequency_setting":80}},
    {"id":"amp","type":"DEMO_AMPLIFIER","params":{"gain_setting":1.25}}
  ],
  "connections": [
    {"from":"osc.out","to":"amp.in"},
    {"from":"amp.out","to":"output.in"}
  ]
}
```

[`read_candidate()` 106–132](../embedded_arena/checks/analog_synthesis.py#L106) requires the exact relative path `circuit.json` and uses [`checks.common.existing_file()`](../embedded_arena/checks/common.py#L19). It reads at most 8,193 bytes to enforce an 8 KiB limit. `_unique_keys()` rejects duplicate JSON keys. The check validates numeric ranges, replaces only the two allowed fields in a freshly loaded seed and compares the entire parsed candidate with that expected object. The schema version must be an integer. Module order, types, contacts and wiring remain fixed. `check()` also requires the first decoded candidate to equal the original.

The [development reference](../data/analog/oscillator-demo-reference.json#L1) contains 100 kHz and gain 0.5. The benchmark stages only the buggy file. Neither the reference nor a calculated gain is part of the configured initial model input. The recorded successful candidate kept the same structure and changed the two values to 100 and 0.85.

### AD2 mapping

[`data/analog/oscillator-demo-profile.json` 5–46](../data/analog/oscillator-demo-profile.json#L5) maps the two abstract modules to the AD2 library.

| Element | Implementation |
|---|---|
| Oscillator | `AnadigmApex\OscillatorSine`, parameter `Fo`, 40–800 kHz |
| Amplifier | `AnadigmApex\GainInv`, parameter `G`, 0.1–10 V/V |
| Signal path | Oscillator `Out` to amplifier `In`, amplifier `Out` to `IOCell1.In` |
| Target | AN231E04, chip type 9, AD2 build 2.8.0.10 |
| Clock binding | Both CAMs' `Clock A` assigned to `Clock 0` |
| Output | `IOCell1` in Output mode, J10 `FPAA0_O1P_TP` to CH1 relative to common ground |
| Export | Four-chip daisy-chain configuration |

The profile also documents a shared ESP32-S3 GPIO4 connection through a 1 kΩ series resistor and ground on Pi pin 39. The scored measurements come from the scope. The profile's 16 MHz master clock, configured maximum 32 MHz SPI speed and desired 100 kHz analog signal describe different quantities. The binding code alone does not establish an independently measured master frequency or all internal divider settings.

```mermaid
flowchart LR
    Osc["OscillatorSine / Fo"] --> Amp["GainInv / G"]
    Amp --> IO["IOCell1 Output"]
    IO --> J["J10 FPAA0_O1P_TP"]
    J --> CH["CH1 relative to shared ground"]
```

### Job identity and compilation

[`analog_synthesis._compile()` 219–247](../embedded_arena/checks/analog_synthesis.py#L219) calls `compiler.make_request()`, inspects AD2 process identities, invokes `compile_circuit()` and traces elapsed time and before/after process lists. It rejects a potentially busy process state and changes in the observed process list rather than indiscriminately terminating AD2 processes.

[`compiler.py` 56–86](../embedded_arena/hardware/analog/compiler.py#L56) canonicalizes the circuit using sorted keys, compact separators, ASCII escaping, UTF-8 encoding and rejection of nonfinite numbers. SHA-256 covers these bytes, independent of indentation. A new UUID identifies each job. The following reconstructs the final job from the saved circuit and receipt. The request file itself is a compiler workspace input.

```json
{
  "schema_version": 1,
  "request_id": "a1ddf775-5198-44c3-9c39-6090f65ccd48",
  "profile_id": "an231e04-osc-demo-v1",
  "target": "AN231E04",
  "circuit_sha256": "590ed5879974fe27e759d32d31b5bde2d85d03ff310ce5a0085606557bf94772",
  "circuit": {
    "schema_version": 1,
    "modules": [
      {"id":"osc","type":"DEMO_OSCILLATOR","params":{"frequency_setting":100}},
      {"id":"amp","type":"DEMO_AMPLIFIER","params":{"gain_setting":0.85}}
    ],
    "connections": [
      {"from":"osc.out","to":"amp.in"},
      {"from":"amp.out","to":"output.in"}
    ]
  }
}
```

[`compile_circuit()` 315–445](../embedded_arena/hardware/analog/compiler.py#L315) serializes compiler access with `_exclusive_compiler_lock()`, stages `request.json`, converts paths through `windows_path()` and runs PowerShell with the job directory and profile. A recovery marker protects against uncertain compiler state following a timeout or abnormal exit. The default subprocess timeout is 60 seconds. If a marker remains, inspect the interrupted job and AD2 state before retrying.

[`scripts/windows/compile_an231e04.ps1`](../scripts/windows/compile_an231e04.ps1#L161) performs the vendor-specific work.

| Lines | Operation |
|---|---|
| 15–129 | Atomic JSON, hashing, `Close-Ad2Instance`, local file checks and `Get-ComItemByName` |
| 161–244 | Check the request, target and candidate |
| 245–270 | Start `AnadigmDesigner2.Application` through COM and prepare a workspace |
| 271–299 | Add the chip and CAMs, set `$oscParam.Value` and `$ampParam.Value`, read the properties back and reject excessive coercion |
| 301–313 | Apply the profile's CAM clock bindings |
| 315–345 | Use `ConnectWire()` and `IsConnected()` for both links. Set the output cell mode before resolving its contact |
| 347–387 | Call `WriteConfigData()` and assemble the configured daisy chain using auxiliary chip exports |
| 397–440 | Clean up compiler resources and publish the result |

[`verify_export()` 155–278](../embedded_arena/hardware/analog/compiler.py#L155) checks the receipt and artifact before the iteration receives `design.ahf`. The final archived `compile-result.json` was:

```json
{
  "schema_version": 1,
  "request_id": "a1ddf775-5198-44c3-9c39-6090f65ccd48",
  "circuit_sha256": "590ed5879974fe27e759d32d31b5bde2d85d03ff310ce5a0085606557bf94772",
  "profile_id": "an231e04-osc-demo-v1",
  "status": "ok",
  "backend": "ad2-com",
  "build": "AnadigmDesigner2 2.8.0.10",
  "diagnostics": [],
  "artifact": {
    "format": "an231e04-primary-ahf",
    "filename": "design.ahf",
    "byte_count": 1040,
    "sha256": "76cc5440e9ef8805aa6e1864ec4d318bad44464c4f19b81208bcb37107062bf6"
  }
}
```

The receipt ties the request to the exported bytes. The COM readback checks requested properties. Neither operation independently decodes frequency and gain from silicon configuration memory.

## SSH and physical programming

[`RemotePiKaController.connect()` 112–149](../embedded_arena/hardware/analog/fpaa/remote.py#L112) starts OpenSSH with `-T`, `BatchMode=yes` and `StrictHostKeyChecking=yes`. The remote interpreter runs `-m embedded_arena.hardware.analog.fpaa.remote --serve`. The child runs in a new session so the controller can manage shutdown when the foreground receives Ctrl+C.

[`remote._serve()` 51–95](../embedded_arena/hardware/analog/fpaa/remote.py#L51) obtains a nonblocking exclusive `fcntl.flock` on `/run/lock/analogarena-pika.lock`, enters `PiKaDriver(chip_select_mode="remapped")` and acknowledges readiness. This mode assumes the matching SPI chip-select routing on the Pi. A competing cooperative worker receives a busy response. The lock covers the worker session, not the entire experiment between ordinary iterations.

### Protocol

`_encode()` and `_reply()` exchange bounded newline-delimited JSON over SSH stdin and stdout. `_exchange()` enforces operation deadlines and parses responses. Below are example messages in protocol order, with the Base64 field abbreviated.

```json
{"operation":"load","ahf":"<Base64 of the ASCII AHF file>"}
{"ok":true,"status":{"cfgflg_b":true,"activate":true,"err_b":true}}
{"operation":"status"}
{"ok":true,"status":{"cfgflg_b":true,"activate":true,"err_b":true}}
{"operation":"close"}
{"ok":true}
```

`RemotePiKaController.load_configuration()` reads the selected artifact and sends its contents. [`_load_remote()` 97–109](../embedded_arena/hardware/analog/fpaa/remote.py#L97) decodes it into a temporary file and calls the local driver. The remote host does not need access to the WSL filesystem. Base64 handles transport encoding. SSH supplies authentication and encryption.

### AHF, SPI and GPIO

[`read_ahf()` and `_decode_ahf()`](../embedded_arena/hardware/analog/fpaa/ahf.py#L11) require one two-digit hexadecimal byte per line, LF or CRLF endings, a header and a body. The expected initial bytes are `00 00 00 00 00 D5 B7 20 01 00`. The native run's 1,040-byte ASCII file decoded into 260 configuration bytes.

[`PiKaDriver.load_configuration()`](../embedded_arena/hardware/analog/fpaa/pika.py#L56) checks the payload limit, resets the board, sends the payload and samples `PiKaStatus`. [`_PiKaTransport`](../embedded_arena/hardware/analog/fpaa/transport.py#L8) uses `RPi.GPIO` and `spidev` on the Pi.

| BCM GPIO | Signal | Role |
|---:|---|---|
| 26 | `RESET_B` | Active-low reset |
| 14 | `LOCAL_ACLK_EN` | Local clock enable |
| 5, 6 | `ACLK_SEL0`, `ACLK_SEL1` | Clock selection |
| 8 | `CE0` | Board configuration select |
| 23 | `CFGFLG_B` | Configuration flag |
| 24 | `ACTIVATE` | Activation status |
| 25 | `ERR_B` | Active-low error flag |

The transport asserts reset, enables the local clock, drives the select lines low, waits 20 ms, releases reset and waits 100 ms. `PiKaDriver.reset()` sends a zero byte and checks `ERR_B`. The primary payload is sent in one `xfer2(list(payload))` call with a 4,096-byte limit. SPI uses bus 0, device 0, mode 0, eight-bit words and MSB first. `require_active()` requires all three status levels high. High `err_b` means the active-low error signal is deasserted. GPIO status cannot identify the exact contents of the device memory.

## Oscilloscope acquisition

[`acquisition.configured_scope()` 24–48](../embedded_arena/hardware/analog/acquisition.py#L24) opens `SDS804XDriver`, checks the identity, configures CH1, sets a rising edge trigger and timebase and calls `verify_settings()`. Both preflight and physical capture use this path. The [profile at lines 47–76](../data/analog/oscillator-demo-profile.json#L47) is the configuration authority.

| Parameter | Profile setting |
|---|---|
| Model and channel | SDS804X, CH1 |
| Attenuation, coupling and input | 1×, DC, 1 MΩ |
| Scale and offset | 0.5 V/div, −1.5 V to center near +1.5 V |
| Trigger | CH1 rising edge at +1.5 V |
| Timebase | 100 µs/div |
| Delay after programming | 1 second |
| Continuous acquisition before single | 5 seconds |
| I/O and trigger deadlines | 5 seconds each |
| Native readiness | 16 attempts, 0.2 seconds between attempts |
| Capture limits | 16,384 samples maximum, interval at most 200 ns |
| Native versus derived Vpp | Difference at most 0.05 V |

The software verifies the instrument menu and descriptor probe factor. The physical probe's mechanical switch requires manual confirmation.

### Transport and sequence

[`_scpi._make_connection()`](../embedded_arena/hardware/analog/_scpi.py#L121) selects the transport. SCPI defines the commands. [`_USBTMCConnection`](../embedded_arena/hardware/analog/usbtmc.py#L57) carries them over USB through PyVISA-py. The alternate socket implementation is `_SCPIConnection`. `_read_block()` handles bounded binary blocks.

1. [`capture()`](../embedded_arena/hardware/analog/acquisition.py#L76) verifies scope settings, opens the Pi worker, programs the AHF and confirms activity. After settling it calls `run_continuous()`, which sends `:TRIG:MODE AUTO`, and waits five seconds. This allows the displayed frequency counter time to refresh.
2. [`read_waveform()` and `read_waveforms()` 283–326](../embedded_arena/hardware/analog/sds804x.py#L283) check channel availability, send `:ACQ:SEQ OFF`, `:ACQ:TYPE NORM` and `:TRIG:MODE SING`. `_wait_for_trigger()` polls `:TRIG:STAT?` for STOP with a deadline. On timeout the driver attempts to stop acquisition.
3. [`_fetch_waveform()` 340 onward](../embedded_arena/hardware/analog/sds804x.py#L340) selects CH1, requests `:WAV:PRE?`, uses the descriptor to choose BYTE or WORD, queries `:WAV:MAXP?` and downloads bounded `:WAV:DATA?` blocks. It checks exact byte counts. The driver uses little-endian sample order and verifies STOP after reading.
4. The acquisition layer saves `waveform.npz` and `wavedesc.bin` before requesting scalar measurements, preserving evidence if they fail. It checks the descriptor's probe factor and finite voltages.
5. [`stopped_measurements()` 246–281](../embedded_arena/hardware/analog/sds804x.py#L246) selects `:MEAS:SIMP:SOUR C1`, enables FREQ and PKPK and queries both with `:MEAS:SIMP:VAL?`. It checks STOP before and after each pair. A temporary `****` triggers a bounded retry without rearming. Invalid numeric data, resumed acquisition or exhausted retries raise an error.
6. The acquisition layer rechecks settings, saves `scope.json` and logs metrics. It requires STOP, interval within limits, matching Vpp within 50 mV and median voltage between 0 and 3.3 V. It records both frequencies. There is no corresponding frequency disagreement threshold.

### Binary descriptor and physical units

[`_decode_preamble()` 61–84](../embedded_arena/hardware/analog/sds804x.py#L61) checks the `WAVEDESC` signature, minimum length, source, counts, finite fields and positive scale factors.

| Byte offset | Meaning |
|---:|---|
| 116 | Sample count |
| 156, 160, 164 | Scale, offset, ADC codes per division |
| 172 | ADC bit width |
| 176, 180 | Sample interval and horizontal delay |
| 324 | Timebase table index |
| 328 | Probe factor |
| 344 | Zero-based source channel |

The driver decodes signed eight-bit codes or little-endian signed 16-bit codes. With code `C[i]`, interval `dt` and a timebase in seconds per division, the conversion is:

```text
V[i] = (C[i] × scale / codes_per_div − offset) × probe
t[i] = delay − 5 × timebase + i × dt
```

The probe multiplier is incorporated once. Applying another factor manually would corrupt the conversion. The mean of the final waveform was 1.50896 V, consistent with the configured center. A constant time-origin shift does not change the interval-based FFT frequency. The host-generated acquisition UUID associates files with a read operation. It is not an instrument-supplied record counter.


## Measurement and scoring

[`measurements.py` lines 4–31](../embedded_arena/hardware/analog/measurements.py#L4) implements the two measured quantities. [`analog_synthesis.evaluate_waveform()` 134–189](../embedded_arena/checks/analog_synthesis.py#L134) validates and scores them using the [objective in the profile](../data/analog/oscillator-demo-profile.json#L77).

### Frequency and amplitude

`calculate_peak_to_peak()` subtracts the minimum voltage from the maximum. `calculate_frequency()` removes the mean with `calculate_offset()`, computes `np.fft.rfft`, builds the frequency axis with `np.fft.rfftfreq` using the mean timestamp difference and selects the largest non-DC magnitude. For N samples:

```text
Vpp = max(v) − min(v)
dt  = mean(diff(t))
k   = argmax(abs(rfft(v − mean(v)))[1:]) + 1
f   = k / (N × dt)
```

The recorded native experiment used 10,000 samples at approximately 100 ns intervals. That is about 10 MS/s and a 1 ms FFT window. A 100 kHz waveform has a 10 µs period, about 100 samples per cycle and about 100 cycles per record. FFT bins are about 1 kHz apart. A physical 100.149 kHz estimate from crossing times can legitimately select the 100 kHz FFT bin.

The final minimum was 0.208333 V, maximum 2.776042 V and mean 1.508962 V. Subtraction gives 2.567708 Vpp. The scope reported 2.567708 Vpp. The near agreement checks conversion consistency on one instrument. It does not establish absolute calibration.

### Validity before scoring

The check requires CH1, one-dimensional arrays of matching shape, finite samples and timestamps, uniform positive spacing and a permitted sample count. Additional requirements include at least 0.25 Vpp, 40–800 kHz, ten cycles, ten samples per cycle and FFT spacing strictly below 1,500 Hz.

The nominal headroom range is 0.15–2.85 V. `outside_headroom` reports the fraction of samples outside it. The original oversized signal may exceed that range. A separate rejection guard compares the 0.1 and 99.9 voltage percentiles with −0.3 and 3.6 V. These checks operate after sampling. They cannot prevent an unsafe transient or certify waveform purity. An invalid waveform returns an invalid evaluation record that `check()` saves before raising a setup error.

### Score and acceptance

```text
frequency_error = abs(measured_hz − 100000)
voltage_error   = abs(measured_vpp − 2.6)
frequency_score = max(0, 1 − frequency_error / 50000)
voltage_score   = max(0, 1 − voltage_error / 1.5)
score           = (frequency_score + voltage_score) / 2
passed          = frequency_error <= 1500 AND voltage_error <= 0.2
```

The intended inclusive bands are **98.5–101.5 kHz and 2.4–2.8 Vpp**. Scoring uses the waveform-derived values. Requested settings identify the candidate, while native scalars provide additional evidence. A high score does not override a failed band. The second native iteration scored 0.909375 with 2.871875 Vpp and failed. The final voltage error of about 0.032292 V gave a voltage score of 0.978472 and a combined score of 0.989236.

## Feedback and experiment records

### How the next prompt changes

`analog_synthesis.check()` returns the shared [`CheckResult` schema](../embedded_arena/schemas.py#L12). The native run's last result was:

```json
{
  "success": true,
  "score": 0.989236099425014,
  "score_unit": "normalized",
  "feedback": "Measured candidate: Fo=100 kHz, G=0.85 V/V.\nPass bands: 98.5–101.5 kHz and 2.4–2.8 Vpp.\nFrequency: 99999.99883139027 Hz\nTarget frequency: 100000.0 Hz\nVpp: 2.567708333333334 V\nTarget Vpp: 2.6 V\nScore: 0.989236099425014\nPassed: True",
  "feedback_image_paths": []
}
```

The terminal shows both measurement paths. The feedback text carries the candidate, measured FFT frequency, measured Vpp, targets, acceptance bands, score and pass flag. It does not separately send the scope's native numbers or a suggested gain. With `feedback: true`, the runner retains this text in the trial history. [`summarize_prior_iterations()`](../embedded_arena/run.py#L520) and [`build_iteration_messages()`](../embedded_arena/run.py#L650) prepare context for the next call. The model can read its updated files, including any notes, before writing another candidate.

This is inference-time adaptation. No model weights are updated and no reinforcement-learning training job runs. In the saved run, agent-authored notes were under `inputs._notes` even where the iteration's separate `notes` field was null. Check both the recorded inputs and the sandbox snapshot when reconstructing decisions.

### Evidence layout

The launcher's root is `${XDG_STATE_HOME:-$HOME/.local/state}/embedded-arena/fpaa-live/runs/`. A typical successful run contains:

```text
run.XVWh12HZ/
├── terminal.log
├── setup/                         selected source and configuration snapshots
├── sandbox/                       working trial directory
└── results/
    ├── run.log                    full JSON-line events
    ├── run_short.log              abbreviated events
    ├── summary.json               model, usage, duration, trials and results
    └── trial_0/
        ├── trial_checkpoint.json
        ├── iter_0/
        ├── iter_1/
        └── iter_2/
            ├── circuit.json        submitted bytes
            ├── compile-result.json
            ├── design.ahf
            ├── hardware-timing.jsonl
            ├── scope.json
            ├── wavedesc.bin        instrument descriptor
            ├── waveform.npz        decoded time_s and voltage_v
            ├── iter_result.json    analog_demo evidence and check summaries
            └── sandbox_snapshot/
                ├── circuit.json
                └── notes.md
```

Printed iteration 1 corresponds to `iter_0`. [`JsonlLogger`](../embedded_arena/run.py#L34) records experiment, trial, model, tool and check events. [`save_evidence()`](../embedded_arena/checks/analog_synthesis.py#L192) preserves the candidate and compiler receipt and replaces `iter_result.json` through a temporary file. [`_write_check_summaries_to_iter_result()`](../embedded_arena/run.py#L1085) merges the generic check output. [`snapshot_sandbox()`](../embedded_arena/run.py#L1207) and [`_save_trial_checkpoint()`](../embedded_arena/run.py#L1245) preserve iteration state before early stopping.

[`acquisition.trace()`](../embedded_arena/hardware/analog/acquisition.py#L18) appends stage records. In the final saved iteration, lines 1–7 of `hardware-timing.jsonl` record `compile` (6.664 s), `scope_verified`, `pi_connected`, `pi_program`, `capture` (5.349 s), `scope_metrics` and `continuous_acquisition`. The capture time includes the five-second continuous interval. The NPZ contains physical-unit arrays. The original ADC byte stream is not archived separately. Treat full model and tool logs as potentially sensitive.

## Resource lifetime and cleanup

The Pi owns the local clock-enable and reset GPIOs. `_PiKaTransport.close()` closes SPI and calls `GPIO.cleanup(pins)`. Releasing pins can change their electrical levels and disrupt output. Closing an SSH worker does not deliberately load the original 80 kHz AHF. The observed loss of the active waveform and a lagging scope display are separate phenomena.

[`check()`](../embedded_arena/checks/analog_synthesis.py#L250) creates a local `ExitStack`. `capture()` enters the configured scope first and the remote controller second. Normal stack unwinding closes the controller before the scope. The worker leaves its driver context, releases its file lock and acknowledges a successful close only after release. [`RemotePiKaController.close()`](../embedded_arena/hardware/analog/fpaa/remote.py#L243) attempts the protocol close and stops its child in a `finally` block.

With `--hold-on-pass` the runner requires `--stop-on-pass`, one trial, one check and `SUPPORTS_HOLD`. The runner places its outer stack in `state.metadata["presentation_stack"]`. On a pass, the check executes:

```python
presentation.enter_context(sessions.pop_all())
presentation.enter_context(acquisition.present(scope, pi, directory))
```

`pop_all()` transfers the registered cleanup operations to a new stack. The outer stack now owns them. [`present()` 57–73](../embedded_arena/hardware/analog/acquisition.py#L57) resumes AUTO acquisition, waits 0.5 seconds, verifies the scope is running, traces the change and yields. The runner can finish checkpoint and summary publication. On normal outer-stack exit, the generator resumes after `yield` and checks the board before printing:

```text
PASS — Physical waveform active.
Press Ctrl+C to release the FPAA and close the demonstration.
```

It polls status every two seconds. Ctrl+C in that loop prints `Releasing the FPAA.` and lets the outer stack close the retained resources. Polling checks the board flags. It does not repeatedly score the live waveform or call the model.

```mermaid
flowchart TD
    Open["Local ExitStack opens scope then Pi"] --> Capture["Program, settle, acquire and evaluate"]
    Capture --> Pass{"Pass and hold enabled?"}
    Pass -->|No| Local["Release Pi, lock and scope"]
    Local --> Next["Publish result and continue or finish"]
    Pass -->|Yes| Transfer["Transfer ownership with pop_all"]
    Transfer --> Resume["Enter present, resume AUTO and yield"]
    Resume --> Publish["Publish checkpoint and summary"]
    Publish -->|Normal exit| Wait["Check board every two seconds"]
    Publish -->|Exception| Close["Unwind retained resources"]
    Wait -->|Ctrl+C or hardware error| Close
    Capture -->|Exception| Abort["Unwind local stack and report failure"]
```

| Situation | Behavior |
|---|---|
| Ordinary bad candidate or missing input | Generic check failure handling can return feedback for a later attempt |
| First submission changes the seed | Explicit setup error from the physical check |
| Valid physical signal misses the target | Save evidence, report failure, release the ordinary session and continue if budget permits |
| Compiler, programming or acquisition failure | Preserve available evidence and trace the error. The physical check raises `ExperimentSetupError` and the runner aborts instead of rewarding unreliable data |
| Pass without hold | Normal local cleanup |
| Error while publishing after resource transfer | Context unwinding bypasses the normal post-yield presentation wait |
| Ctrl+C during presentation | Release retained sessions through normal context cleanup |
| Hard kill, power loss or network failure | Normal Python cleanup and remote acknowledgment cannot be guaranteed. Inspect instrument and board state before reuse |

## Recorded experiments

### Native run matching the reviewed source

Local archive `~/.local/state/embedded-arena/fpaa-live/runs/run.XVWh12HZ`. See `terminal.log` lines 1–20, `results/summary.json` lines 1–100 and `results/trial_0/iter_{0,1,2}/`. The ten archived setup files matched the reviewed checkout byte-for-byte. These were the launcher, YAML, buggy circuit, profile, runner, check, acquisition, compiler, scope driver and remote controller. This run preceded publication of the commit. The archive does not freeze the deployed PowerShell script, remote installation or every dependency.

Arena recorded one GPT-5.4 low-reasoning trial, three of five iterations, eight model calls, eight tool calls, 19,327 input tokens, 1,484 output tokens and 20,811 total tokens. The recorded duration was 79.4752 seconds before the indefinite hold. The terminal log records entry into presentation mode and the release message. That message alone does not independently measure the released GPIOs.

| Iteration | Fo kHz | G V/V | FFT kHz | Native CH1 kHz | Rising crossings kHz | Waveform Vpp | Native Vpp rounded | Outside headroom | Score | Result |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 80 | 1.25 | 80.000 | 80.085 | 80.197747 | 3.461458 | 3.4615 | 48.85% | 0.512847 | FAIL |
| 2 | 100 | 0.94 | 100.000 | 100.100 | 100.148557 | 2.871875 | 2.8719 | 14.25% | 0.909375 | FAIL |
| 3 | 100 | 0.85 | 100.000 | 100.000 | 100.148937 | 2.567708 | 2.5677 | 0% | 0.989236 | PASS |

The previous read-only review independently recalculated the FFT and Vpp from the saved arrays, checked the descriptor interval against the timestamp spacing and fitted a period to linearly interpolated rising crossings of 1.5 V. All three records had 10,000 samples with interval `1.0000000116860974e-7` s. Crossing estimates are independent analyses of the same samples and are not used by the benchmark. The final capture ID was `72c4005114c040b29508c77460f9c9b7`. Its `native_attempts` value of 2 shows that readiness retries were exercised.

The original candidate's frequency score was about 0.6 and amplitude score about 0.425694. Its large headroom excursion is consistent with an oversized signal. It does not quantify hard clipping. The agent's saved notes describe proportional adjustment. Retrospectively, `1.25 × 2.6 / 3.461458 ≈ 0.939` explains the second gain, and `0.94 × 2.6 / 2.871875 ≈ 0.851` explains the third. These are recorded model decisions, not instructions in the task. The second result missed the upper amplitude limit by 71.875 mV. The final result was approximately 32.292 mV below the target center.

All canonical candidate and AHF hashes matched their receipts. Each AHF decoded to 260 bytes. The three file hashes were distinct.

| Iteration | AHF SHA-256 |
|---|---|
| 1 | `2d600853073a3afacad11d91912dea9fb68a52395d33ddf2ab0ded461e4ef7fc` |
| 2 | `5cbc1fd0e73c9a61d939e9a32364f540b258d9c217c73b5d3f7c9206d43ae4f8` |
| 3 | `76cc5440e9ef8805aa6e1864ec4d318bad44464c4f19b81208bcb37107062bf6` |

### Earlier physical evidence

These archives predate the native launcher. They illustrate the debugging history and should be distinguished from native integration tests.

| Archive under `~/.local/state/embedded-arena/fpaa-live/` | Finding |
|---|---|
| `runs/run.1wBi8TRz` | Historical readings of 0.3431, 0.3560 and 0.3577 Vpp were consistent with a 10× probe and 1× scope mismatch. The physical switch position was not independently archived for each capture |
| `runs/run.exJ5dL9G` | Corrected acquisition measured approximately 3.3260, 2.9500 and 2.2031 Vpp. No pass in three iterations |
| `runs/run.xWuAJGEo` | External launcher passed at 100 kHz setting, gain 0.8783 and 2.640625 Vpp, score about 0.986458 |
| `runs/run.pZq7jdFC` | Another external run passed at gain 0.859 and 2.64375 Vpp, score about 0.9854 |
| `diagnostic.m8oZ0Fv6/short2.png` | The upper counter retained about 80 kHz while CH1 and waveform crossings indicated about 100 kHz. The upper display and CH1 scalar can update independently |
| `validation.pb1FmOtn/` | Dedicated saved-AHF validation included held and released states, GPIO and lock evidence. This earlier external workflow helped establish the need to retain the hardware session |

The successful measurements establish that 2.6 Vpp within tolerance is achievable on the tested fixture. The reviewed code specifies the target but does not establish why its original author selected exactly 2.6 Vpp.


## Source navigation

The tree groups the files used in the demonstration and the nearby comparison and development paths. The tables below give entry points for live code navigation.

```text
.
├── .env.example
├── pyproject.toml
├── configs/
│   ├── environments/empty.yaml
│   └── benchmarks/
│       ├── analog/pika/oscillator/hil.yaml
│       ├── thermal/esp32/room/hil.yaml
│       └── power/max78000/peak-current/hil.yaml
├── data/analog/
│   ├── oscillator-demo-buggy.json
│   ├── oscillator-demo-reference.json
│   └── oscillator-demo-profile.json
├── embedded_arena/
│   ├── cli.py, run.py, schemas.py, exceptions.py
│   ├── llms/          base.py, openai.py, claude.py, gemini.py, ollama.py, cli.py
│   ├── sandbox/       sandbox.py
│   ├── tools/         sandbox.py
│   ├── checks/        common.py, analog_synthesis.py
│   └── hardware/analog/
│       ├── acquisition.py, compiler.py, ad2_wrapper.py
│       ├── measurements.py, sds804x.py, _scpi.py, usbtmc.py
│       └── fpaa/      ahf.py, exceptions.py, pika.py, remote.py, transport.py
├── scripts/
│   ├── run_fpaa_demo.sh
│   ├── run_fpaa_oscillator.py
│   └── windows/       compile_an231e04.ps1, ad2_session_server.ps1
├── docs/experiments.md
└── tests/
    ├── test_analog_demo_check.py
    ├── test_analog_demo_compiler.py
    ├── test_fpaa_native.py
    ├── test_pika.py
    ├── test_remote_pika.py
    ├── test_sds804x.py
    └── test_usbtmc.py
```

### Arena files under embedded_arena

These are existing framework modules. The runner contains the native extensions described above.

| File and source lines | Responsibilities and links to other modules |
|---|---|
| [`cli.py` 8–19](../embedded_arena/cli.py#L8) | `main(argv)` dispatches the console script to `run.main()` |
| [`run.py` 34–215](../embedded_arena/run.py#L34) | `JsonlLogger`, `deep_merge`, `load_yaml_with_base`, `parse_config_overrides`, `load_config`, dynamic check, model and tool loading |
| [`run.py` 279–475](../embedded_arena/run.py#L279) | `extract_json_object`, `union_field_names`, `normalize_final_inputs`, `validate_final_inputs`, `check_input_instructions` and `system_prompt` bridge model text and typed submissions |
| [`run.py` 520–1078](../embedded_arena/run.py#L520) | Prior result summaries, next actions, `sandbox_file_inventory`, `build_forced_final_messages` and `run_single_iteration` connect the LLM and tools |
| [`run.py` 1081–1301](../embedded_arena/run.py#L1081) | `failed_check`, `run_checks`, merged results, snapshots, sandbox preparation, checkpoint and output handling |
| [`run.py` 1302–1672](../embedded_arena/run.py#L1302) | Experiment stack, configuration checks, model initialization, trial loop, early exit, publication and CLI parsing |
| [`schemas.py` 8–103](../embedded_arena/schemas.py#L8) | `StrictBaseModel`, `CheckResult`, `ConfigTask`, `ConfigCheck`, `ConfigPermissions`, `ConfigFile`, `ConfigEnvironment`, `Config` and `RunState` define shared contracts |
| [`llms/base.py` 9–91](../embedded_arena/llms/base.py#L9) | `ToolCall`, `LLMResponse`, `LLMAPIError`, `LLMAdapter`, `parse_json_arguments`, `usage_from_openai` and `normalize_usage` normalize provider output |
| [`llms/openai.py` 18–231](../embedded_arena/llms/openai.py#L18) | `build` creates `OpenAIAdapter`. `_complete_responses`, `_convert_tool_for_responses` and `_messages_to_responses_input` translate Arena messages to provider requests. `_complete_chat` supports the alternative path |
| [`llms/claude.py` 18](../embedded_arena/llms/claude.py#L18), [`gemini.py` 16](../embedded_arena/llms/gemini.py#L16), [`ollama.py` 18](../embedded_arena/llms/ollama.py#L18), [`cli.py` 12](../embedded_arena/llms/cli.py#L12) | `ClaudeAdapter`, `GeminiAdapter`, `OllamaAdapter` and `CLIAdapter` are alternate providers outside this run |
| [`sandbox/sandbox.py` 61–242](../embedded_arena/sandbox/sandbox.py#L61) | `Sandbox` manages the workspace. `clean`, `_resolve_relative_path`, `open`, `_validate_command` and `run` handle file and command boundaries. `copy_to_playground` at 304 stages inputs |
| [`tools/sandbox.py` 4–153](../embedded_arena/tools/sandbox.py#L4) | `tools(state)` binds permission-filtered function schemas to workspace operations |
| [`checks/common.py` 15–36](../embedded_arena/checks/common.py#L15) | `sandbox_path` and `existing_file` locate the candidate |
| [`exceptions.py`](../embedded_arena/exceptions.py) | `ExperimentSetupError` distinguishes infrastructure failure from an ordinary failed check |

### FPAA-specific modules

The first two paths start in `embedded_arena/checks/`. The remaining Python paths are relative to `embedded_arena/hardware/analog/`.

| File and source lines | Responsibilities and relationships |
|---|---|
| [`analog_synthesis.py` 25–132](../embedded_arena/checks/analog_synthesis.py#L25) | `Input`, `load_profile`, `preflight`, `_unique_keys` and `read_candidate` validate configuration and sandbox data |
| [`analog_synthesis.py` 134 onward](../embedded_arena/checks/analog_synthesis.py#L134) | `check` calls `_compile`, `acquisition.capture`, `evaluate_waveform` and `save_evidence`, then returns a shared `CheckResult` |
| [`acquisition.py` 18 onward](../embedded_arena/hardware/analog/acquisition.py#L18) | `trace`, `configured_scope`, `require_active`, `present` and `capture` manage the physical sequence and return waveform, metrics and live sessions |
| [`compiler.py` 35–278](../embedded_arena/hardware/analog/compiler.py#L35) | `CompiledAHF`, `CompileFailure`, `_canonical_circuit_bytes`, `make_request`, `windows_path` and `verify_export` establish the job and artifact contracts |
| [`compiler.py` 279 onward](../embedded_arena/hardware/analog/compiler.py#L279) | `_exclusive_compiler_lock`, `_atomic_write_bytes`, `compile_circuit`, `check_environment` and `ad2_processes` coordinate Windows execution |
| [`fpaa/remote.py` 42–109](../embedded_arena/hardware/analog/fpaa/remote.py#L42) | Worker protocol, lock, temporary AHF file and `PiKaDriver` dispatch |
| [`fpaa/remote.py` 112–268](../embedded_arena/hardware/analog/fpaa/remote.py#L112) | `RemotePiKaController` exposes `connect`, `load_configuration`, `get_status`, `_status_request`, `_exchange` and `close`. `main` starts the remote worker |
| [`fpaa/ahf.py` 11 onward](../embedded_arena/hardware/analog/fpaa/ahf.py#L11) | `read_ahf` and `_decode_ahf` convert the vendor export to SPI bytes |
| [`fpaa/pika.py` 15–91](../embedded_arena/hardware/analog/fpaa/pika.py#L15) | `PiKaStatus` and `PiKaDriver` wrap reset, configuration, status and cleanup |
| [`fpaa/transport.py` 8 onward](../embedded_arena/hardware/analog/fpaa/transport.py#L8) | `_PiKaTransport.open`, `reset`, `transfer`, `status`, `close` and `close_after_failure` encapsulate local GPIO and SPI |
| [`fpaa/exceptions.py` 4–16](../embedded_arena/hardware/analog/fpaa/exceptions.py#L4) | `FPAAError`, `AHFError`, `PiKaHardwareError` and `PiKaConnectionError` classify failures |
| [`sds804x.py` 30–137](../embedded_arena/hardware/analog/sds804x.py#L30) | `AcquisitionTimeout`, `Waveform`, `_Preamble`, `_decode_preamble` and `SDS804XDriver` define the record format and connection |
| [`sds804x.py` 142–281](../embedded_arena/hardware/analog/sds804x.py#L142) | `configure_channel`, `set_timebase`, `configure_edge_trigger`, `measure`, `verify_settings`, `run_continuous`, `is_stopped` and `stopped_measurements` |
| [`sds804x.py` 283 onward](../embedded_arena/hardware/analog/sds804x.py#L283) | `read_waveform`, `read_waveforms`, `_wait_for_trigger` and `_fetch_waveform` return time and voltage arrays with channel, interval, capture ID and descriptor |
| [`_scpi.py` 8–121](../embedded_arena/hardware/analog/_scpi.py#L8) | `SCPIError`, socket transport, `_read_block` and connection factory |
| [`usbtmc.py` 17 onward](../embedded_arena/hardware/analog/usbtmc.py#L17) | `_new_manager`, `_visa_manager`, `discover_usbtmc` and `_USBTMCConnection` handle VISA resources, text queries and binary blocks |
| [`measurements.py` 4–31](../embedded_arena/hardware/analog/measurements.py#L4) | `calculate_peak_to_peak`, `calculate_amplitude`, `calculate_offset`, `calculate_rms` and `calculate_frequency` implement signal metrics. Only frequency and Vpp enter this score |

### Supporting paths outside the primary experiment

- [`ad2_wrapper.py` 43–386](../embedded_arena/hardware/analog/ad2_wrapper.py#L43) provides `AD2ComWrapper` with `Connect`, `Create_design`, `Create_chip`, `Connect_wire`, `Export_ahf`, `Close` and inspection methods. `_rpc` communicates with [`scripts/windows/ad2_session_server.ps1` 74 onward](../scripts/windows/ad2_session_server.ps1#L74). The demonstration uses the job-based compiler described above.
- [`scripts/run_fpaa_oscillator.py` 46–164](../scripts/run_fpaa_oscillator.py#L46) is a separate direct hardware utility that can use the reference design. It bypasses the AI experiment loop.
- [`docs/experiments.md` 130–160](experiments.md#L130) describes native experiment usage.

## Tests and limitations

### What the tests cover

| Test source | Scope |
|---|---|
| [`tests/test_analog_demo_check.py` 99 onward](../tests/test_analog_demo_check.py#L99) | `CheckImportTests`, `EvaluateWaveformTests` (119), `LoadProfileTests` (208), `ReadCandidateTests` (264) and `SaveEvidenceTests` (388) exercise validation, scoring and artifacts |
| [`tests/test_analog_demo_compiler.py` 91 onward](../tests/test_analog_demo_compiler.py#L91) | Valid receipts, request digests, Windows path quoting, mismatched receipts, invalid artifacts, compiler lifecycle, missing prerequisites and `AD2ComWrapperTests` (410) |
| [`tests/test_fpaa_native.py` 21–38](../tests/test_fpaa_native.py#L21) | `test_stopped_retries_do_not_rearm` and `test_scope_readback` |
| [`tests/test_fpaa_native.py` 138 onward](../tests/test_fpaa_native.py#L138) | `test_config_only`, `test_cli_run`, `test_capture_failure_aborts_and_releases`, `test_no_hold_on_summary_failure`, `test_unchanged_first_submission_required` and `test_hold_requires_early_stop` |
| [`tests/test_pika.py` 20](../tests/test_pika.py#L20) and [`tests/test_remote_pika.py` 47](../tests/test_remote_pika.py#L47) | `PiKaTests` and `RemotePiKaTests` exercise local driver and remote protocol behavior |
| [`tests/test_sds804x.py` 46](../tests/test_sds804x.py#L46) and [`tests/test_usbtmc.py` 14](../tests/test_usbtmc.py#L14) | `SDS804XTests` and `USBTMCTests` exercise instrument commands, decoding and transport behavior |

The offline native tests exercise actual CLI dispatch, runner and benchmark code with substituted model iteration, sandbox, compiler and hardware dependencies. They test orchestration and exceptions without proving electrical behavior. Earlier validation reported 114 passed tests and 127 passed subtests, and reproduction of six historical capture scores from `run.exJ5dL9G` and `run.xWuAJGEo`. These are historical reports, not a fresh test run for this guide. The three independently analyzed native records provide separate physical evidence.

### Failure points and next improvements

| Risk or limitation | Consequence and practical response |
|---|---|
| Probe switch or wiring differs from the profile | A plausible but incorrectly scaled signal may agree with native scope measurements because both paths share one instrument. Confirm probe, ground and output manually |
| Scope USB unavailable or permissions incorrect | Preflight fails. Confirm attachment, VISA resource and WSL access before starting a paid trial |
| Compiler path, COM build, busy AD2 state or recovery marker | Preflight checks paths, while real compilation can still fail. Inspect the job, receipt and process state before another launch |
| SSH key, host identity, Pi packages, SPI routing or occupied board | Preflight only checks the host variable. Actual worker startup or programming can fail later |
| Trigger timeout, unavailable scalar or scope resumed during readout | Capture aborts. Examine `hardware-timing.jsonl`, descriptor and saved samples. Avoid combining metrics from different records |
| Upper counter lags | The five-second AUTO interval helps refresh it. The software queries CH1 FREQ, not every display indicator. Compare CH1, waveform and timestamps |
| No native frequency agreement gate | A valid-looking disagreement can still reach scoring. Consider an independently validated frequency consistency check in a future revision |
| FFT quantization and harmonics | The largest non-DC bin may be a harmonic or fall on the wrong side of a tolerance boundary. Longer records, interpolated peaks or period fitting could improve resolution |
| Peak-to-peak sensitivity to spikes | A single extreme sample can affect the result. Consider separately reporting fundamental amplitude, THD, SNR, stability and clipping |
| Fixed topology and one fixture | Success establishes two-parameter tuning on this bench. It does not establish arbitrary topology synthesis, support for every FPAA or a population success rate |
| Incomplete deployment provenance | Archive the Git revision, dependency versions, deployed PowerShell and Pi worker hashes, raw ADC stream, instrument calibration and explicit post-close status in future runs |
| Shared external dependencies | API availability, latency, Docker, WSL interoperability and hardware conditions affect repeatability. No model success is guaranteed within five iterations |

For a stronger research comparison, evaluate proportional control, random search and numerical optimization against multiple model trials using the same measurement rules. Compare physical evaluations, elapsed time, cost and pass rate. More flexible CAM selection would also require topology, routing and electrical validation.


## Presentation scripts

### Thirty-second introduction

> We extended Embedded Arena to evaluate AI agents on physical analog hardware. GPT-5.4 receives a faulty oscillator and edits its frequency and gain. Our software compiles the design in AnadigmDesigner2, programs a PiKa FPAA through a Raspberry Pi and measures the actual output with a Siglent oscilloscope. The model uses those measurements to revise its design. In a recorded native experiment, it reached 100 kilohertz and 2.57 volts peak-to-peak in three iterations.

### Two-minute architecture explanation

> Embedded Arena already manages the language model, sandbox, tool calls, benchmark configuration, iterations and feedback. Our project extends that framework to evaluate physical analog circuits.
>
> The experiment controller runs in WSL2. We launch the standard Arena command with a YAML task. Its check name tells the runner to load our analog synthesis module. GPT-5.4 receives a JSON circuit with a sine oscillator and an inverting amplifier. It can adjust frequency and gain within specified limits. The topology stays fixed.
>
> When the model submits the circuit path, trusted software validates the design. A Windows PowerShell process uses the AnadigmDesigner2 COM interface to create the analog modules, set their properties, connect them and export an AHF configuration. The controller verifies the export against its compiler receipt.
>
> An SSH worker on a Raspberry Pi then claims the board, controls its clock and reset pins and transfers the configuration through SPI. The FPAA produces a real analog voltage. A Siglent oscilloscope measures it on channel one.
>
> We use SCPI over USBTMC to download the waveform. We calculate its dominant frequency with an FFT and its peak-to-peak voltage from the extrema. We record the scope's native measurements for comparison. The measured errors determine the score and become feedback for the next attempt.
>
> Both targets must pass. The trial can stop early, and presentation mode keeps the Pi session active while the oscilloscope resumes continuous acquisition. We can inspect the physical output before releasing the board with Ctrl+C.

### Five-minute technical walkthrough

**Minute 1 — Define the task.** Open the oscillator `hil.yaml` and `oscillator-demo-buggy.json`. Show 80 kHz and 1.25 V/V. Explain the goal of 100 kHz ±1.5 kHz and 2.6 Vpp ±0.2 V. Point out that the first submission must preserve the seed, giving a measured baseline. Show the two editable fields and fixed connections. Explain how `feedback: true` allows the next attempt to use the physical result.

**Minute 2 — Locate the integration point.** Open `embedded_arena/run.py` at 179, 201, 854 and 1116. Walk from dynamic loading through provider construction and model tools to `run_checks()`. Show the final JSON path and the YAML-controlled profile. Open `analog_synthesis.py` at 250. Explain that the shared check signature lets Arena evaluate the circuit without putting oscilloscope commands in its core experiment loop.

**Minute 3 — Follow the physical configuration.** Show `compiler.make_request()` and the PowerShell CAM creation at lines 271–345. Identify `Fo`, `G`, `ConnectWire()`, output mode and `WriteConfigData()`. Explain the request ID and two hashes. Point to the Pi. Follow `RemotePiKaController.load_configuration()` to `_load_remote()`, `PiKaDriver.load_configuration()` and `_PiKaTransport.transfer()`. Distinguish ASCII AHF, Base64 transfer and binary SPI bytes. Explain why the Pi keeps the clock enabled.

**Minute 4 — Explain measurement validity.** Point to CH1 and the 1× switch. Show `acquisition.capture()` and `SDS804XDriver.stopped_measurements()`. Explain one second of settling, five seconds of continuous acquisition and the subsequent single record. Show how the descriptor supplies the real sample interval and voltage scaling. Explain mean removal, FFT peak selection and maximum minus minimum. Compare the two measurements on the terminal. The native values come from the scope's CH1 measurement subsystem.

**Minute 5 — Explain the decision.** Use the live results or explicitly identify the historical example. The baseline produced 80 kHz and 3.46 Vpp. The second attempt corrected frequency but produced 2.872 Vpp, so its score of 0.9094 still failed. The third reached 2.568 Vpp and passed. Show `summary.json`, the waveform and compiler receipt. Explain how the outer stack preserves the active session after the score has been saved. Invite inspection of the waveform before pressing Ctrl+C.

### Live sequence

1. Show the YAML and buggy circuit. Keep credentials and historical solutions off the live agent screen.
2. Run the configuration verification before the talk. Explain its limits if asked.
3. Start `bash scripts/run_fpaa_demo.sh` once. Note the printed archive directory.
4. During compilation, explain the host, Windows and Pi boundaries. During settling, explain why native scalars and waveform data come from a stopped record.
5. Read each candidate, both frequency and Vpp measurements, score and pass flag. Explain the actual changes the model made. Do not promise the historical sequence will repeat.
6. If the run passes, show the live waveform and the hold message. No additional model calls are needed during the hold. Press Ctrl+C when the audience has finished inspecting the signal.
7. If the trial ends without a pass or aborts, report that outcome honestly. Use the labeled historical archive to explain a successful run without silently substituting it for the live result.

## Questions to prepare for

**What is an FPAA, and how does it differ from an FPGA?** An FPAA configures analog signal-processing resources and their interconnections. An FPGA configures digital logic and routing. The demonstrated circuit produces a continuously varying physical voltage.

**What did the AI generate?** It edited the oscillator frequency and amplifier gain in a structured circuit. AD2 generated the device configuration. The agent submitted the workspace path through Arena's normal response interface.

**Why JSON?** It separates a small, inspectable candidate from vendor automation. The evaluator can reject unauthorized topology changes before accessing hardware.

**Who wrote the experiment runner?** The original Embedded Arena project supplied `run.py`. This project added optional preflight, early stopping and retained hardware sessions. The benchmark-specific evaluation lives in `analog_synthesis.py` and the analog hardware modules.

**Why keep a shell script?** It prepares this WSL installation, creates a unique archive and invokes the normal CLI. The same benchmark can run directly with `embedded-arena run`.

**Why use three operating environments?** WSL2 runs the Linux experiment stack, Windows runs AD2 COM automation, and the Raspberry Pi owns the physical SPI and GPIO interfaces. Docker isolates agent command execution within the controller workflow.

**How do you know the requested design was compiled and programmed?** The candidate digest, request ID, compiler receipt and AHF hash establish export identity. The worker reports programming and board status, and the measured output changes. The device does not return a full memory digest.

**Why keep SSH open?** The worker owns the control pins and board lock. Closing it releases the GPIOs and can change reset or clock conditions. Holding the session keeps those resources under control during observation.

**How do you guard against stale samples?** Request a single capture after continuous acquisition, wait for STOP, verify channel and descriptor, and check STOP through scalar polling. The host UUID associates files. It does not independently prove instrument freshness.

**Why might the upper counter show 80 kHz while CH1 shows 100 kHz?** The upper indicator can lag after reconfiguration. CH1 FREQ is the queried scalar. Compare the waveform periods, captured samples and CH1 measurement, and distinguish a live waveform from a stopped display.

**Why calculate frequency independently?** Saved samples support repeatable analysis and a check against the scope. At 1 kHz FFT spacing, a crossing estimate of 100.149 kHz and a dominant bin of 100 kHz are compatible.

**Why can 0.9094 fail?** The score grades proximity. Passing independently requires both errors inside their limits. The second recorded voltage exceeded 2.8 Vpp.

**Can the agent change its objective or see a reference gain?** The profile comes from trusted YAML. The agent receives the buggy circuit and desired output. The configured input excludes the reference. The development reference gain of 0.5 differs from the recorded passing gain of 0.85.

**Is the AI learning through reinforcement learning?** It adapts proposals from measurements in context. This experiment does not train the model or update its weights.

**Could a conventional controller solve this?** Yes. Proportional adjustment is a plausible baseline for two variables. The demonstrated contribution is an evaluation environment for agent-driven engineering with physical feedback. Comparative efficiency requires separate controlled trials.

**Is the waveform a perfect sine?** The selected CAM generates a sine signal, but a passing score only establishes frequency and amplitude within tolerance. Harmonics and distortion require additional metrics.

**What was the hardest debugging problem?** Making the evidence trustworthy across probe attenuation, scope display timing, compiler artifact identity and GPIO lifetime. A valid-looking number from the wrong scale or physical state would undermine the feedback loop.

**How reproducible is the result?** Each candidate, export receipt, waveform, configuration and score can be examined after the run. Model variability, fixture differences, instrument calibration and deployed software versions limit exact repetition.

**What are the main contributions?** The project adds a native analog benchmark, a verified AD2 export path, remote PiKa programming with managed resources, physical oscilloscope acquisition and a closed feedback loop that lets an AI agent revise a circuit using measured errors.

**One-sentence takeaway:** We extended Embedded Arena so an AI agent can edit an analog circuit, compile it for a physical FPAA, measure its electrical output and use that evidence to satisfy a quantitative engineering specification.

