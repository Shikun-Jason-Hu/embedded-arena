Iteration 2: refined gain from iteration 1 feedback while keeping frequency at 100 kHz.
Formula used: gain_next = gain_current * target_vpp / measured_vpp = 0.93 * 2.6 / 2.871875 = 0.8413043478.
Updated circuit.json to frequency_setting=100, gain_setting=0.8413.
Reasoning: frequency already measured 99,999.9988 Hz, essentially perfect; only Vpp was high at 2.871875 V. Assuming near-linear Vpp vs gain, this should land near 2.6 Vpp.
If still high next iteration, apply same proportional rule again using new measured Vpp.
