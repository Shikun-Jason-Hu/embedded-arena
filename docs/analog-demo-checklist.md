# Two-developer delivery checklist

**Target demonstration: Tuesday, December 15, 2026.** Full acceptance requires a physical buggy baseline and an agent-generated correction that passes both measured bands. A successful compiler probe, scripted rewrite or mock test is evidence of its own stage.

[Design and bench choices](analog-demo-design.md) · [File and function assignments](analog-demo-implementation.md) · [Shared contracts](analog-demo-interface.md) · [Commands](analog-demo-runbook.md)

## Developer A · Instruments and Embedded Arena

- [ ] Own oscilloscope and function generator communication, SCPI commands, waveform acquisition, and measurement validation. Bring up each instrument independently using an approved reference signal or load.
- [ ] Own Embedded Arena integration, benchmark fixtures and prompts, scoring, AI automation, and result evaluation. Test acquisition, invalid waveforms, scoring, feedback, and cleanup with mock hardware. Develop against Developer B's Python contract and fake without Pi access.

## Developer B · Raspberry Pi and FPAA

- [ ] Own the entire Pi/FPAA subsystem, including the computer-side OpenSSH client path, remote file transfer and command execution, Pi setup, SPI/GPIO, AHF loading, and FPAA status verification. Reuse and qualify the existing remote controller and worker, implementing any missing pieces.
- [ ] Deliver the documented Python interface and a local fake or contract fixture to A. Verify first light with a board-approved existing AHF such as the bundled `pikapy/4osc.ahf`. Record the AHF digest, wiring, raw status, capture reference, and lock release/reconnect.

## Shared work

- [ ] Agree on the Pi API, compiler job and output contract, and evidence requirements before component implementation. After the initial instrument and Pi tasks, jointly install and qualify AD2, investigate licensing and COM automation, implement the compiler wrapper and fake backend, and validate AHF exports and job receipts.
- [ ] Investigate independent and reverse-engineered compiler alternatives together and record the compatibility evidence.
- [ ] Work together on final system integration, physical experiments, debugging, and the demonstration. B operates the Pi and A operates acquisition and scoring during joint bench runs.

## Dependencies and daily milestones

This is the canonical schedule for the December 15, 2026 demonstration. Agree on both interfaces first. Start with known-AHF Pi bring-up, SCPI validation, and mocked Embedded Arena work. These tasks can proceed without compiler access. The vendor expects to deliver AD2 on December 10. Begin shared compiler implementation after initial independent bring-up. AD2 installation and COM testing depend on software access. Full acceptance requires verified compiler output from each submission and a stable physical capture path. December 12–13 are contingency days.

| Day | Developer A | Developer B | Joint exit evidence |
|---|---|---|---|
| Wed Dec 9 | Check scope and generator access and start SCPI and reference-signal checks. | Check Pi setup, SSH identity, and SPI/GPIO access. | Agree on Python and compiler job contracts. Identify an approved first-light AHF. |
| Thu Dec 10 | Finish initial SCPI and reference acquisition checks. | Finish initial SSH, transfer, and known-AHF programming checks. Share Python usage and fake/status samples. | Vendor software expected. After initial checks, begin joint installation and licensing checks if delivered. Record first-light evidence and any open gates. |
| Fri Dec 11 | Validate benchmark scoring and feedback using mock hardware. | Confirm Pi status, lock cleanup, and reconnect. | Pair on COM, wrapper implementation, and AHF validation as access permits. Use fake receipts if software is pending. Select the demo track based on the evidence. |
| Sat Dec 12 | If needed, address acquisition, scoring, or mock-feedback issues. | If needed, address SSH, SPI/GPIO, status, or vendor export issues. | Record recovered gates and any remaining blocker. |
| Sun Dec 13 | If needed, rehearse evidence capture and benchmark presentation. | If needed, rehearse a clean known-AHF load and reset/reconnect. | Fallback is ready. Before the full-track AI rehearsal, require two candidate-matched physical captures, passing reference and failing buggy measurements, and a working scripted feedback loop. |
| Mon Dec 14 | Run acquisition, scoring, and scripted then AI verification as the selected track permits. | Verify Pi programming, status, and wiring during captures. | Debug and integrate together, run repeat physical experiments, and rehearse the selected demo track. |
| Tue Dec 15 | Present waveform results, benchmark behavior, and AI evidence. | Repeat the bench setup and present Pi first-light and status evidence. | Demonstrate the selected track and archive the artifacts and open issues. |

## Live demonstration and evidence

Use these steps for the full automated demo. See the fallback tracks below for other outcomes.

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

AD2 licensing remains unresolved, COM automation needs qualification, and no usable independent compiler has been verified. Keep all bench and mock work moving while these gates are open.

| Track | Entry gate and demonstration |
|---|---|
| Full automated | A verified backend generates a fresh, candidate-matched AHF for the target, and the joint bench run passes. Show the physical baseline and agent-generated correction with both measured bands and a confirmation capture. |
| Operator-assisted | If licensed AD2 can export the exact submitted graph but automation fails, use candidate-matched exports and record the request, source digest, AHF digest, and operator steps. Report operator-assisted compilation. |
| Reduced scope | If candidate compilation is unavailable, B loads an approved existing AHF and verifies status while A captures repeated physical waveforms and evaluates measurement stability. A separately demonstrates the scripted benchmark, scoring, and AI feedback with mocks. Archive the known-AHF digest, raw captures, status, and mock logs. Report fresh candidate compilation and autonomous physical correction as unmet. If a bench gate is also open, present only verified stages and identify the failed gate. |
