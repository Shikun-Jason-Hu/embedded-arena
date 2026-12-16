# FPAA recovery archive, 2026-12-16

This branch is an evidence snapshot. Use the fpaa-native-integration branch for development and live demos. The isolated demo source was compared with revision 4e35eb1 and matched it apart from environment files, caches and later local documentation and reference additions. The Pi worker checkout was clean at eb047c6b05b7097ac5c5d055c8b51acec4620bd8, reachable in the native history. Its older remote.py is intentional historical information. Do not assume the Pi worker and host used identical revisions.

## Restore on a fresh computer

1. Clone https://github.com/Shikun-Jason-Hu/embedded-arena.git with branch fpaa-native-integration. Follow docs/fpaa-computer-switch.md. Reconstruct .env privately using .env.example, configure SSH and install licensed AD2 with the AN231E04 CAMs. Copy scripts/windows/compile_an231e04.ps1 to a Windows drive. The archived Windows jobs are examples, not a working job root.
2. From that clone run the following to extract the evidence in a separate folder without switching your active branch.

```bash
git fetch origin
git worktree add --detach ../fpaa-evidence origin/backup/fpaa-experiments
(cd ../fpaa-evidence/fpaa-archive && sha256sum -c SHA256SUMS)
```

3. Run the native offline suite with python -m pytest -q tests in the configured virtual environment. Use bash scripts/run_fpaa_demo.sh --check-config only with the scope connected. The command without --check-config uses paid inference and real hardware.
4. To inspect the older stash without applying it, use git stash show -p origin/backup/fpaa-oscillator-stash. That branch points at the original two-parent stash commit. Its illustrative profile is incomplete. Keep it separate from working settings.

## Inventory

- bench/runs contains 14 launcher directories. See trials.csv for summary availability, timestamps and recorded outcomes. Use results/trial_0/iter_N to match candidates, AHF exports, compiled receipts, sampled waveforms, scope readbacks, and sandbox snapshots where available. Failed starts may contain only setup and terminal output. Results from early mismatched-probe runs should not be used as calibrated references.
- bench/diagnostic.*, validation.* and readiness.* contain historical measurement and cleanup evidence, images and hardware-only baseline checks. The original isolated launch.sh depended on a sibling demo checkout of 4e35eb1 and a local virtual environment. Use the tracked native launcher for new work.
- windows contains project-authored PowerShell scripts and project-specific exports from the Windows FPAA outputs directory, including historical development probes. The deployed script was under compiler-check.mO2n3ADT. Do not execute archived development scripts or load old AHF files without reviewing them.
- launchers includes pre-native code, original.patch and external launcher variants. development contains early scripted and hybrid experiments, which are separate from live GPT evidence. Historical paths and old credentials must not be assumed valid.
- tests contains software-only test logs, a pre-rebase compiler test snapshot and host Python distribution versions. Use the repository's pyproject.toml for installation. The older integration revision acddd97 had failures. The native suite passed. No hardware experiment or inference was run during backup.
- SHA256SUMS covers the archive contents apart from itself. The archive uses raw bytes to preserve waveform and AHF digests. Use Linux checkout and verify before analysis.

## Privacy and exclusions

The archive omits .env, private keys, credentials, installers, proprietary software and libraries, caches, duplicated tar files, process/recovery markers, most host diagnostics and shortened duplicate logs. Model/tool events in run.log keep timing and usage while removing message payloads, responses and tool arguments/results. Trial summaries and agent notes retain engineering feedback. Known local network addresses were replaced with placeholders. Do not expect the reconstructed logs to match original log digests. For exact raw logs or workstation settings, use separate authorized encrypted storage. Local and historical filenames in evidence can refer to the previous workstation.
The development compiler-test backup includes an unresolved historical merge snapshot marked .conflict.txt for reference only. It is excluded from test discovery.
