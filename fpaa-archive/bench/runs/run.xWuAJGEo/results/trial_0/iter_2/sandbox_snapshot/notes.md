Iteration 0: submitted original unchanged circuit per instruction. Original params were frequency_setting=80 kHz, gain_setting=1.25 V/V; measured 80 kHz and 3.265625 Vpp.

Iteration 1: updated only allowed params to frequency_setting=100 and gain_setting=1.0. Actual measured result was 99,999.999 Hz and 2.959375 Vpp, so frequency mapping is direct and Vpp scales with gain around Vpp ≈ 2.959375 * gain at 100 kHz.

Iteration 2: kept frequency_setting=100 and reduced gain_setting to 0.8783, computed from 2.6 / 2.959375 = 0.8783068783, to target about 2.6000 Vpp while holding frequency at 100 kHz. If this somehow misses, next try tiny gain trims around 0.8783.
