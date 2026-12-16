Iteration 0: submitted original unchanged circuit per instruction. Original params were frequency_setting=80 kHz, gain_setting=1.25 V/V; measured 80 kHz and 3.265625 Vpp.

Iteration 1: updated only allowed params to frequency_setting=100 and gain_setting=1.0. Rationale: frequency appears to map directly to output frequency; Vpp appears proportional to gain, so 1.25 -> 3.265625 Vpp implies 1.0 -> about 2.6125 Vpp, which should pass the 2.4-2.8 Vpp band. If needed next iteration, fine-tune gain slightly around 0.995 and frequency around 100.
