# FPAA integration review · 2026-12-16

The local merge `122ceb7` incorporates both incoming commits. The executable logic matches the validated native branch. Python introspection and PowerShell help now expose expanded documentation.

## History and decision

After fetching origin, both local FPAA tips matched their remote counterparts. The common ancestor was `9089cde`. Before merging, I created local branch `backup/fpaa-native-before-integration-20261216` at `be1b0a3`.

The native side had three unique commits. `4e35eb1` connected the oscillator benchmark to the Arena CLI, acquisition and evaluation lifecycle. `13346ee` documented setup and operation. `be1b0a3` preserved reference compiler files and a Siglent capture. All remain in the first-parent history.

| Incoming commit | Contribution |
| --- | --- |
| `36aff32` | Help and comments for the persistent Windows AD2 session server and the separate single-job compiler, covering COM ownership, circuit construction, export and cleanup. |
| `acddd97` | Python documentation for the AD2 wrapper, compiler validation and recovery, FPAA exports, AHF decoding, exceptions, PiKa programming, remote sessions and SPI/GPIO transport. |

Both commits were relevant. A reviewed non-fast-forward merge preserves their ancestry and records future merge progress. Cherry-picking would duplicate commit identities. Manual porting offered no separate feature to isolate. No new backend, dependency or hardware path was needed.

## Compatibility review

Only two paths changed on both sides. In `embedded_arena/hardware/analog/compiler.py`, the incoming comment described clearing recovery state for candidate rejection alone. The older condition would miss completed worker errors. I retained the native comment and condition requiring a receipt and either `candidate_error` or `worker_completed`. This keeps recovery protection for unconfirmed failures and preserves backend diagnostic logs.

Git combined the remote controller documentation cleanly with the native `start_new_session=True` setting in `fpaa/remote.py`. The controller can still send close before terminal interrupts end SSH. Acquisition, scope code, scoring, CLI, profiles, reference implementations and test files are unchanged relative to the native tip.

## Offline verification

I used a temporary Python 3.12 environment with project dependencies and pytest because the workspace environment lacked pytest. I ran the same command on an archive of `be1b0a3` and the resolved working tree.

```sh
python -m pytest -q tests/test_analog_demo_check.py tests/test_analog_demo_compiler.py tests/test_fpaa_native.py
```

| Tree | Tests passed | Subtests passed | Failures |
| --- | ---: | ---: | ---: |
| Native baseline | 56 | 81 | 0 |
| Integrated | 56 | 81 | 0 |

The suites cover candidate and measurement validation, compiler receipts and failure paths, mocked AD2 sessions, scope readback, CLI behavior and cleanup. For both the incoming delta from the common ancestor and the resolved delta from native, all eight Python ASTs matched after removing docstrings. Both PowerShell scripts matched after stripping comments, blank lines and trailing whitespace. The merge passed `git diff --check`.

PowerShell verification was static. No live Windows COM, Raspberry Pi, scope, physical experiments or paid LLM calls were used. The full repository suite was outside this focused check.

## Local handoff

The merge and this separate report commit leave `fpaa-native-integration` four commits ahead of origin, including both incoming commits. The only untracked entry is the pre-existing `.vscode/` directory. No unresolved conflicts remain. Local `fpaa-integration` remains at `acddd97` and `main` at `693b97e`. Nothing was pushed.
