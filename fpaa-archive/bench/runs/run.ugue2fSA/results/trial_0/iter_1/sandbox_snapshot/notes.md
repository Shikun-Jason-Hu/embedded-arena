Iteration 1: Tuned only allowed params based on iteration 0 feedback.
- frequency_setting: 80 -> 100, assuming direct kHz mapping since measured frequency was essentially 80 kHz.
- gain_setting: 1.25 -> 0.9768, scaled by target Vpp/current Vpp = 2.6/3.3270833333.
Expected if linear: ~100 kHz and ~2.6 Vpp. If next feedback still misses, use ratio correction again.
