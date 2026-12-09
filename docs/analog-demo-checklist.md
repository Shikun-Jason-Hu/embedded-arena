# Two-developer delivery checklist

**Deadline: Tuesday, December 15, 2026.** Full acceptance requires a physical buggy baseline and an agent-generated correction that passes both measured bands. A successful compiler probe, scripted rewrite or mock test is evidence of its own stage.

[Design and bench choices](analog-demo-design.md) · [File and function assignments](analog-demo-implementation.md) · [Shared contracts](analog-demo-interface.md) · [Commands](analog-demo-runbook.md)

## Developer A · Windows compiler and fixed circuit

Estimated 3–4 focused workdays plus bench coordination.

- [ ] **0.5–1 day · COM and WSL activation.** Verify registered AD2 build, licensed account, process bitness, WSL launch and format-0 export. Exercise a local failure and recovery. Finish with a fresh AHF and matching compiler build evidence.
- [ ] **1 day · Fixed circuit and profile.** Verify one oscillator and one amplifier, preferably GainInv when compatible. Record real keys, contacts, input/output compatibility, options, clock and IO settings, legal parameter ranges and units. Verify chip/address and physical output wiring with B. No profile receives `verified: true` while mappings remain placeholders.
- [ ] **1 day · Restricted PowerShell compiler.** Own `scripts/windows/compile_an231e04.ps1`. Implement the exact job contract and two fixed routes. Export and compare the reference and mistuned graph. Reject unknown fields, wiring and invalid settings, and verify process cleanup.
- [ ] **0.5–1 day · Qualification.** Own `data/analog/oscillator-demo-profile.json`, `oscillator-demo-buggy.json`, and `oscillator-demo-reference.json` (all under `data/analog/`). With B, repeat three fresh captures per fixture, publish calibration values, prove the buggy case misses both bands and the reference passes both, and freeze revision. Keep the reference out of the sandbox seed.
- [ ] **Handoff.** Record PowerShell path, AD2/library build, actual parameter units/bounds and contact mappings, profile ID, known settings, sample valid and rejected receipts, and physical wiring/measurement evidence. Confirm B can compile both fixtures without editing the Windows script.

## Developer B · WSL launcher, measurement and benchmark

Estimated 4–5 focused workdays plus live run.

- [ ] **0.5–1 day · Host and instruments.** Prove WSL Docker isolation, Pi SSH with lock and known AHF, and SDS804X acquisition via LAN. Use USB/IP only if needed. Validate actual CH1, sample count, scaling and re-arm. Share scope settings and physical variability with A.
- [ ] **1–1.5 days · Check and compiler interface.** Own `embedded_arena/hardware/analog/compiler.py` and `embedded_arena/checks/analog_synthesis.py`. Start against the illustrative interface and test-only fakes. Finish Windows path handling, response matching, timeout/recovery marker, strict candidate validator and unit tests with no physical calls on invalid output.
- [ ] **1 day · Capture and scoring.** Own the sample-cap change in `embedded_arena/hardware/analog/sds804x.py` and the two-metric scoring and evidence functions in the check. Prove device lifetime, clean release, bench-stable FFT/Vpp, and sensible feedback on invalid acquisition.
- [ ] **0.5 day · YAML and scripted checks.** Own `configs/benchmarks/analog/pika/oscillator/hil.yaml`, `.env.example`, `tests/test_analog_demo_check.py`, `tests/test_analog_demo_compiler.py`, and the changes to `tests/test_sds804x.py`. Verify the model sees the buggy seed and declared units, receives prior feedback, and cannot select the reference or override operator settings.
- [ ] **0.5–1 day · Run and evidence.** Run the manual and scripted benchmarks first. Run a real model with three-iteration budget. Verify the baseline digest and source edit, acquisition provenance, both corrected metrics and figure. Preserve all artifacts for review.

## Dependencies and daily milestones

A's COM probe and B's mock integration can start independently after agreeing on the [job contract](analog-demo-interface.md). Pi and scope first light can use a previously approved AHF while AD2 is being tested. A verified compiled two-CAM waveform and repeated measurements block final range, tolerance and prompt selection. An uncertain compiler or board state blocks physical runs until recovered.

| Day | Developer A | Developer B | Exit evidence |
|---|---|---|---|
| Tue Dec 8 | Confirm installer/license and COM ProgID/bitness, review installed sample. | Set up WSL/Docker and freeze JSON/receipt contract. | Independent launch and validation probes ready. |
| Wed Dec 9 | Prove WSL-launched COM, exact CAM/contacts and export. | Verify Pi first light and scope independently using known AHF; begin compiler fake and candidate tests. | Gate: fresh export accepted by loader plus a known physical trace. Start operator fallback if automation is blocked. |
| Thu Dec 10 | Finish two fixed routes and produce reference/buggy exports. | Implement validated launcher/check and score against fakes; add sample cap. | Mock tests pass and mock receipts are refused by physical path. |
| Fri Dec 11 | Confirm wiring/clock, measure fixtures repeatedly with B and freeze profile. | Exercise real compile/program/capture, measure repeats and freeze objective and scope settings. | Both physical metrics reproducibly separate buggy and reference. |
| Sat Dec 12 | Contingency for AD2 registration, export or routing. | Contingency for Pi network, trigger/readout, scaling or USB/IP. | Document outstanding gates and fallback evidence. |
| Sun Dec 13 | Verify clean-start and timeout recovery. | Run manual and two-iteration scripted benchmark; confirm feedback/artifacts. | Reproducible physical baseline/reference, separate from AI proof. |
| Mon Dec 14 | Support live bench and record provenance. | Run real model and review both metric errors and source revision. | Candidate acceptance or explicit unmet gate, with evidence. |
| Tue Dec 15 | Re-run compiler and bench setup from clean state if needed. | Present live demo or recorded evidence; verify tests and archive results. | Report shows exactly which automation and physical acceptance gates passed. |

## Live demonstration and evidence

1. Show the released two-CAM topology, verified physical wiring/profile and buggy `circuit.json`. Explain target bands and the two editable settings without revealing reference values.
2. Start a fresh real-model experiment. The first submitted artifact must match the seeded buggy circuit. Show the newly generated AHF digest, first acquisition ID, visible trace, measured frequency and Vpp, and the feedback delivered to the agent.
3. Show the agent's parameter edits and recorded reasoning or optional notes if supplied. Check the graph is unchanged. Compile and program the revision. Show a distinct acquisition ID, fresh receipt and trace from the revised design.
4. Compare absolute frequency and Vpp errors with the baseline on the same setup. Require original failure of both metrics, corrected pass of both metrics within the three-iteration budget, and repeat a corrected capture to confirm the difference exceeds observed repeatability. Distinguish independent recapture from a model attempt. Preserve any unsuccessful attempts.
5. Report a simple topology/wiring figure, paired before/after waveform plots on shared axes, and a table of submitted settings, measured frequency/Vpp, errors, limits, scores and acquisition IDs. Include raw NPZ traces, source diff, compiler receipts and digests, scope configuration, AD2 build and profile revision, and the relevant feedback/tool transcript. A photo or screenshot provides context; the raw captures and matched receipts establish provenance.

### Acceptance coverage

| Stage | Pass evidence |
|---|---|
| Compiler-only | Native and WSL invocations use matching fresh job files; two valid variants export; malformed input returns bounded diagnostics; cleanup and retry gates work. |
| FPAA-only | Approved AHF programs over WSL-to-Pi SSH, raw status is recorded, physical signal is observed, lock releases and reconnects. |
| Scope-only | Correct identity, sane scale/timebase and repeated stopped captures with distinct IDs. Verify readout limit and instrument validity windows on the bench. |
| Mock integration | Two iterations exercise validation, receipts, device lifetime, metrics, score and feedback using fake scope and Pi. Public physical path rejects the mock receipt. |
| Physical integration | Manual buggy capture and scripted buggy/reference capture use real compiler, real Pi, and real scope. Each waveform ties to a distinct source and AHF digest. |
| AI debugging | Fresh seed measured, agent receives feedback, changes only settings, revised real waveform improves both errors and meets both bands, and recapture confirms. |

### Blockers and fallback

| Blocker | Response |
|---|---|
| COM only fails when launched from WSL | Run the same trusted compile script manually in the licensed Windows desktop against each private job. Verify source digest and resulting AHF. Label the run operator-assisted compiler. |
| COM automation fails entirely | Recreate the exact submitted graph and values in AD2 GUI, inspect it, export primary AHF, and stage a receipt tied to the candidate. Use the existing Pi/SCPI tools for actual baseline and revised captures, keeping operator records separate from the physical automated check. The operator translates the candidate without repairing it. |
| Export incompatible, no stable output, transport unavailable or agent misses target | Show the independently successful stages with explicit outcome labels. If only the known oscillator AHF and mocks work, demonstrate those separately and report the oscillator-amplifier debugging gate unmet. Never substitute mock measurements or a known unrelated AHF for the submitted graph. |
