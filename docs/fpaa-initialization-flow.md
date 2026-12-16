# FPAA initialization and first physical evaluation

This trace follows a fresh `bash scripts/run_fpaa_demo.sh` trial on `fpaa-native-integration` at `4e35eb1`. The recorded example is `run.XVWh12HZ`. Terminal iteration 1 is Python index 0 and directory `iter_0`.

**GPT runs before the first physical baseline measurement.** Arena configures and verifies the oscilloscope during preflight, stages the original circuit in the workspace, then asks GPT to submit it unchanged. Compilation, PiKa programming and scored acquisition happen only after submission. In the recorded run the first physical configuration programmed by Arena was **80 kHz, gain 1.25**. The first edited design, **100 kHz, gain 0.94**, was programmed in iteration 2. The state of the board before this trial is unspecified.

## Where the circuit lives

| Role | Exact path |
|---|---|
| Repository seed on WSL | `/home/stlp/project/embedded-arena-fpaa/data/analog/oscillator-demo-buggy.json` |
| Run directory for the example, called `$dir` below | `/home/stlp/.local/state/embedded-arena/fpaa-live/runs/run.XVWh12HZ` |
| Launcher archive of the original | `$dir/setup/oscillator-demo-buggy.json` |
| Active WSL workspace during this trial | `/home/stlp/.local/state/embedded-arena/fpaa-live/runs/run.XVWh12HZ/sandbox/` |
| Editable WSL file during this trial | `/home/stlp/.local/state/embedded-arena/fpaa-live/runs/run.XVWh12HZ/sandbox/circuit.json` |
| Agent file-tool path | `circuit.json`, relative to the workspace |
| Docker working directory and mounted file when a command runs | `/app` and `/app/circuit.json` |
| Submitted file saved by the check | `$dir/results/trial_0/iter_0/circuit.json` |
| End-of-iteration workspace snapshot | `$dir/results/trial_0/iter_0/sandbox_snapshot/circuit.json` |

The [seed JSON, lines 1–29](../data/analog/oscillator-demo-buggy.json#L1) sets `frequency_setting` at line 8 and `gain_setting` at line 15. The [task YAML, lines 1–18](../configs/benchmarks/analog/pika/oscillator/hil.yaml#L1) instructs the model to submit it unchanged first. [Lines 24–36](../configs/benchmarks/analog/pika/oscillator/hil.yaml#L24) select `analog_synthesis.py`, enable feedback and map the only initial input:

```yaml
environment:
  _base_: empty.yaml
  permissions:
    network: false
  files:
    - src: data/analog/oscillator-demo-buggy.json
      dst: circuit.json
```

The [check's SEED constant, line 22](../embedded_arena/checks/analog_synthesis.py#L22) points independently to the repository original. The reference circuit is excluded. The launcher archive, working copy and submitted evidence serve separate purposes.

## Initialization call chain

1. [`scripts/run_fpaa_demo.sh:12–14,39–47`](../scripts/run_fpaa_demo.sh#L39) creates a unique directory under `${XDG_STATE_HOME:-$HOME/.local/state}/embedded-arena/fpaa-live/runs`. The shell `cp` at lines 44–45 archives selected files under `setup/`. **Arena itself stages the editable file later.** Line 46 supplies `--sandbox-path "$dir/sandbox"` and `--output-dir "$dir/results"`. The random suffix changes on every launch. Direct CLI runs can use other paths.
2. [`pyproject.toml:31–32`](../pyproject.toml#L31) registers the console script. [`embedded_arena/cli.py:8–15`](../embedded_arena/cli.py#L8) dispatches `main()` to [`embedded_arena/run.py:1671–1672`](../embedded_arena/run.py#L1671) → `run_experiment(parse_args())` → [`_run_experiment(args, sessions)` at 1302–1319](../embedded_arena/run.py#L1302).
3. [`run.py:158–198`](../embedded_arena/run.py#L158) implements `load_config()` → `load_checks()` → `load_check_module()` in the runner's startup sequence. The YAML check name resolves to `embedded_arena/checks/analog_synthesis.py`. The loader executes the module and requires `Input` and `check`.
4. [`run.py:1324–1331`](../embedded_arena/run.py#L1324) calls [`analog_synthesis.preflight():66–97`](../embedded_arena/checks/analog_synthesis.py#L66). It verifies the seed mapping, offline environment and profile, calls [`compiler.check_environment():447–458`](../embedded_arena/hardware/analog/compiler.py#L447), checks the Pi host variable and enters [`acquisition.configured_scope():24–48`](../embedded_arena/hardware/analog/acquisition.py#L24). This identifies the scope, configures CH1, trigger and timebase, verifies readback and closes the scope connection. There is no AD2 compile, Pi SSH session, AHF transfer or scored waveform read here. `--check-config` exits here, before staging a trial.
5. [`run.py:1331`](../embedded_arena/run.py#L1331) calls [`build_llm():201–207`](../embedded_arena/run.py#L201) → [`llms/openai.py:231` `build()`](../embedded_arena/llms/openai.py#L231) → [`OpenAIAdapter.__init__():21–40`](../embedded_arena/llms/openai.py#L21). Constructing the adapter reads options and credentials. The first inference HTTP request comes later.
6. [`run.py:1384–1387`](../embedded_arena/run.py#L1384) constructs [`Sandbox.__init__()`, `embedded_arena/sandbox/sandbox.py:67–95`](../embedded_arena/sandbox/sandbox.py#L67). It resolves the host path, creates the directory and writes a sandbox marker. [`run.py:1404–1410,1451–1455`](../embedded_arena/run.py#L1451) enters the fresh-trial branch and calls `prepare_sandbox(config, sandbox, config_path)` **before logging trial_start**.
7. [`run.py:1228–1238`](../embedded_arena/run.py#L1228) calls `sandbox.clean()`, loops over `config.environment.files`, tries the YAML directory first and falls back to `REPO_ROOT / file.src` for this seed. It calls `sandbox.copy_to_playground(str(src), file.dst)`. [`Sandbox.copy_to_playground():304–320`](../embedded_arena/sandbox/sandbox.py#L304) resolves the destination via [`_resolve_relative_path():174–181`](../embedded_arena/sandbox/sandbox.py#L174), then executes **`shutil.copy(src_path, dest_path)` at line 320** for the JSON file.
8. [`run.py:1457–1485`](../embedded_arena/run.py#L1457) constructs `RunState`, optionally supplies the presentation stack, enters the iteration loop at index 0, calls `build_iteration_messages()` and invokes `run_single_iteration()`.

The fresh-trial copy is outside the iteration loop. Subsequent iterations share the workspace. A resumed trial can instead seed the workspace and overlay a checkpoint snapshot [at lines 1410–1435](../embedded_arena/run.py#L1410). On normal trial completion [line 1576](../embedded_arena/run.py#L1576) calls `sandbox.clean()`. The example's live directory now contains only its marker. Use the archived iteration copies for inspection.

## First GPT call, submission and hardware sequence

| Order | Function path and source |
|---|---|
| 1. Request inference | [`run.py:854–891`](../embedded_arena/run.py#L854) `run_single_iteration()` → `llm.complete(messages, active_tools)` at 891 → [`embedded_arena/llms/openai.py:42–57`](../embedded_arena/llms/openai.py#L42) `OpenAIAdapter.complete()` → default GPT-5 path [`_complete_responses():104–124`](../embedded_arena/llms/openai.py#L104) → `requests.post()` at 124. The chat compatibility path uses line 75. |
| 2. Read the original file | In the recorded run GPT requested `READ_FILE`. [`run.py:209–215`](../embedded_arena/run.py#L209) `load_tool_registry()` registers [`embedded_arena/tools/sandbox.py:4–20`](../embedded_arena/tools/sandbox.py#L4) `tools(state)`. The runner dispatches the call and appends the result [at 961–991](../embedded_arena/run.py#L961). `read_file()` calls [`Sandbox.open():182–189`](../embedded_arena/sandbox/sandbox.py#L182) on WSL. Only `RUN_COMMAND` invokes [`Sandbox.run():205–242`](../embedded_arena/sandbox/sandbox.py#L205), which bind-mounts the same directory at `/app`. The first iteration needed no Docker command. |
| 3. Submit the unchanged candidate | The next model call returned the submission. [`run.py:1045–1047`](../embedded_arena/run.py#L1045) calls `extract_json_object()` and `normalize_final_inputs()`. The relevant agent field is `{"circuit_path":"circuit.json"}`. YAML fixes `demo_profile`. [Lines 1516–1521](../embedded_arena/run.py#L1516) call `run_checks()`, which constructs `module.Input` and invokes `module.check(state, check_input)` [at 1172–1173](../embedded_arena/run.py#L1172). |
| 4. Enforce baseline | [`embedded_arena/checks/analog_synthesis.py:250–261`](../embedded_arena/checks/analog_synthesis.py#L250) `check()` → `load_profile()` → [`read_candidate():106–132`](../embedded_arena/checks/analog_synthesis.py#L106) → `save_evidence()`. Lines 258–259 compare parsed JSON against `json.loads(SEED.read_text())` when `index == 0`. A valid but changed initial candidate raises `ExperimentSetupError` before compilation. Whitespace differences do not change JSON equality. |
| 5. Compile | [`analog_synthesis.py:219–247,261–262`](../embedded_arena/checks/analog_synthesis.py#L219) `_compile()` → [`compiler.make_request():72–86`](../embedded_arena/hardware/analog/compiler.py#L72) → `ad2_processes()` → [`compile_circuit():315–445`](../embedded_arena/hardware/analog/compiler.py#L315). Windows PowerShell runs the configured script. [`scripts/windows/compile_an231e04.ps1:271–387`](../scripts/windows/compile_an231e04.ps1#L271) sets Fo and G, connects the CAMs and exports with `WriteConfigData()`. `compiler.verify_export()` validates the receipt and AHF. |
| 6. Program | [`analog_synthesis.py:263–264`](../embedded_arena/checks/analog_synthesis.py#L263) opens an `ExitStack` and calls [`acquisition.capture():76–91`](../embedded_arena/hardware/analog/acquisition.py#L76). It reopens the scope, enters [`RemotePiKaController`, `fpaa/remote.py:132–165,251–253`](../embedded_arena/hardware/analog/fpaa/remote.py#L132) and calls `pi.load_configuration(ahf)`. The Pi worker [`_serve()` → `_load_remote()`, lines 51–109](../embedded_arena/hardware/analog/fpaa/remote.py#L51) receives the Base64 AHF over SSH. [`PiKaDriver.load_configuration():56–71`](../embedded_arena/hardware/analog/fpaa/pika.py#L56) calls `read_ahf()`, `reset()`, [`_PiKaTransport.transfer()`](../embedded_arena/hardware/analog/fpaa/transport.py#L96) via SPI and `get_status()`. |
| 7. Measure | [`acquisition.py:89–140`](../embedded_arena/hardware/analog/acquisition.py#L89) checks active status, settles for one second, runs AUTO for five seconds and calls [`SDS804XDriver.read_waveform()` → `read_waveforms()` → `_wait_for_trigger()` → `_fetch_waveform()`, lines 283 onward](../embedded_arena/hardware/analog/sds804x.py#L283). [`stopped_measurements():246–281`](../embedded_arena/hardware/analog/sds804x.py#L246) reads native CH1 frequency and Vpp while stopped. |
| 8. Score and feed back | [`analog_synthesis.py:265`](../embedded_arena/checks/analog_synthesis.py#L265) calls [`evaluate_waveform():134–189`](../embedded_arena/checks/analog_synthesis.py#L134). [`measurements.py:4–31`](../embedded_arena/hardware/analog/measurements.py#L4) computes waveform Vpp and dominant non-DC FFT frequency. The check returns `CheckResult`. [`run.py:1536–1566`](../embedded_arena/run.py#L1536) records feedback, snapshots and checkpoints. [`build_iteration_messages():650–758`](../embedded_arena/run.py#L650) supplies the baseline feedback to the next iteration. |

**Edge case.** The equality guard is keyed to iteration index zero. If a submission is missing or malformed, ordinary errors can become a failed check [in `run.py:1174–1187`](../embedded_arena/run.py#L1174) without any hardware operation. A later iteration could then become the first actual programming operation. A well-formed changed seed on iteration zero instead causes an explicit setup abort. There is no separate unconditional baseline acquisition before inference.

## Recorded evidence

For the saved native run, the following are event timestamps from `$dir/results/run.log` on 2026-12-15 UTC. They mark log events, not HTTP request start times.

| Log line | UTC | Event |
|---:|---|---|
| 2 | 08:45:04.078803 | Fresh trial started after staging |
| 3 | 08:45:04.081291 | Iteration index 0 started |
| 4 | 08:45:06.230122 | First model call logged |
| 5 | 08:45:06.231222 | Only tool call in this iteration, `READ_FILE circuit.json` |
| 6 | 08:45:10.778309 | Second model call logged |
| 7 | 08:45:29.174366 | Physical `analog_synthesis.py` check completed |
| 8 | 08:45:29.179419 | Iteration index 1 started |

Under `$dir/results/trial_0/iter_0/`, `hardware-timing.jsonl` lines 1–6 record compile, scope verification, Pi connection, programming of this iteration's AHF, capture and metrics. Capture ID `a20d0a3facb34bc0ad9ee57c274c3040` measured **80.000 kHz by FFT, 80.085 kHz native CH1 and 3.461458 Vpp**. The baseline failed with score 0.512847. The next iteration used the first edited parameters.

The repository seed, submitted `iter_0/circuit.json` and `iter_0/sandbox_snapshot/circuit.json` matched byte-for-byte when checked. Their raw file SHA-256 was `dd05f39cbd50ea8bfe10d720f6e85f2f2a86dc43ab8cffd54e8a94c58b61bc71`. This is a file-byte comparison. The compiler separately hashes canonicalized JSON.

For the wider architecture and scoring equations see [the FPAA architecture guide](fpaa-architecture-guide.md).
