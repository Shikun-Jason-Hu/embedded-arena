Iteration 1 changes: updated circuit.json only within allowed params.
- frequency_setting: 80 -> 100 based on feedback showing measured frequency tracks setting directly.
- gain_setting: 1.25 -> 0.94 based on estimated linear relation Vpp ≈ 3.4614583333 / 1.25 = 2.7691666667 Vpp per gain=1, so target 2.6 Vpp implies gain ≈ 0.939.
If next feedback misses Vpp slightly, tune gain around 0.94 proportionally. If frequency misses, nudge frequency_setting by same kHz error.
