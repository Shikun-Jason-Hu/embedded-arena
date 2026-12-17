# Native FPAA source documentation coverage

Compared with local commit `962f600` on December 16, 2026. The inventory covers all 35 Python, Bash, PowerShell and YAML files changed since the merge base with `main`. It includes native dependencies, standalone tools, reference implementations and offline tests. Shared `run.py` counts only the two experiment entry points involved in resource ownership. The other upstream functions are unchanged.

**337/337 functions and 41/41 classes documented.** Counts show documented/total. A zero denominator means no definitions. Python counts include nested functions, properties, constructors and test helpers. Shell counts use adjacent Bash comments or PowerShell synopsis blocks. Headers credit Shikun Jason Hu for documentation only. Existing source credits remain in place.

| File | Classes | Functions | Header | Verification |
|---|---:|---:|---|---|
| `configs/benchmarks/analog/pika/oscillator/hil.yaml` | 0/0 | 0/0 | Yes | Parsed YAML passed |
| `embedded_arena/checks/analog_synthesis.py` | 1/1¹ | 8/8 | Yes | AST passed |
| `embedded_arena/hardware/analog/__init__.py` | 0/0 | 0/0 | Yes | AST passed |
| `embedded_arena/hardware/analog/_scpi.py` | 2/2 | 11/11 | Yes | AST passed |
| `embedded_arena/hardware/analog/acquisition.py` | 0/0 | 5/5 | Yes | AST passed |
| `embedded_arena/hardware/analog/ad2_wrapper.py` | 2/2 | 21/21 | Yes | AST passed |
| `embedded_arena/hardware/analog/compiler.py` | 2/2 | 13/13 | Yes | AST passed |
| `embedded_arena/hardware/analog/compiler_reference.py` | 2/2 | 8/8 | Yes | AST passed |
| `embedded_arena/hardware/analog/fpaa/__init__.py` | 0/0 | 0/0 | Yes | AST passed |
| `embedded_arena/hardware/analog/fpaa/ahf.py` | 0/0 | 2/2 | Yes | AST passed |
| `embedded_arena/hardware/analog/fpaa/exceptions.py` | 4/4 | 0/0 | Yes | AST passed |
| `embedded_arena/hardware/analog/fpaa/pika.py` | 2/2 | 8/8 | Yes | AST passed |
| `embedded_arena/hardware/analog/fpaa/remote.py` | 3/3 | 17/17 | Yes | AST passed |
| `embedded_arena/hardware/analog/fpaa/transport.py` | 1/1 | 9/9 | Yes | AST passed |
| `embedded_arena/hardware/analog/measurements.py` | 0/0 | 13/13 | Yes | AST passed |
| `embedded_arena/hardware/analog/sdg1022x.py` | 2/2 | 16/16 | Yes | AST passed |
| `embedded_arena/hardware/analog/sds804x.py` | 4/4 | 23/23 | Yes | AST passed |
| `embedded_arena/hardware/analog/usbtmc.py` | 1/1 | 11/11 | Yes | AST passed |
| `embedded_arena/run.py` | 0/0 | 2/2 | Yes | AST passed |
| `examples/check_sdg1022x.py` | 0/0 | 1/1 | Yes | AST passed |
| `examples/check_sds804x.py` | 0/0 | 1/1 | Yes | AST passed |
| `examples/load_pika_configuration.py` | 0/0 | 1/1 | Yes | AST passed |
| `scripts/run_fpaa_demo.sh` | 0/0 | 2/2 | Yes | Commands, bash -n passed |
| `scripts/run_fpaa_oscillator.py` | 0/0 | 4/4 | Yes | AST passed |
| `scripts/windows/ad2_session_server.ps1` | 0/0 | 3/3 | Yes | PowerShell text passed |
| `scripts/windows/compile_an231e04.ps1` | 0/0 | 7/7 | Yes | PowerShell text passed |
| `scripts/windows/compile_an231e04_reference.ps1` | 0/0 | 5/5 | Yes | PowerShell text passed |
| `tests/test_analog_demo_check.py` | 6/6 | 31/31 | Yes | AST passed |
| `tests/test_analog_demo_compiler.py` | 3/3 | 26/26 | Yes | AST passed |
| `tests/test_fpaa_native.py` | 0/0 | 15/15 | Yes | AST passed |
| `tests/test_pika.py` | 1/1 | 14/14 | Yes | AST passed |
| `tests/test_remote_pika.py` | 1/1 | 13/13 | Yes | AST passed |
| `tests/test_sdg1022x.py` | 1/1 | 11/11 | Yes | AST passed |
| `tests/test_sds804x.py` | 2/2 | 22/22 | Yes | AST passed |
| `tests/test_usbtmc.py` | 1/1 | 14/14 | Yes | AST passed |

¹ 40 of 41 classes have Python docstrings. The remaining class, `Input`, has a class comment and field comments. A class docstring would add a description to the Pydantic schema. The first line of `check.__doc__` also feeds the agent catalog. The generated schema, check instructions and system prompt matched the baseline byte for byte.

## Verification method and limits

- Compared complete Python ASTs including type comments after removing module, class and function docstrings and ignoring source positions. No runtime code changes were required. The eight placeholder measurement helpers still return None.
- Compared shell files line by line after removing standalone comments, help blocks and blank lines. Checked Bash syntax and compared parsed YAML values. PowerShell verification was static. No Windows worker, instrument preflight, physical acquisition or paid model call ran.
- Ran all eight listed test modules with Python 3.12 on the baseline and documented tree. Both passed 114 tests and 127 subtests. These tests use simulated hardware and local subprocesses.

```bash
python -m pytest -q tests/test_{analog_demo_check,analog_demo_compiler,fpaa_native,pika,remote_pika,sdg1022x,sds804x,usbtmc}.py
```
