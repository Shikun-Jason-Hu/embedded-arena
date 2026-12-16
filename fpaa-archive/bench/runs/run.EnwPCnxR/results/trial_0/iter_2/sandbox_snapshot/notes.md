Iteration 2: Adjusted only gain_setting based on iteration 1 feedback.
Known mapping from feedback:
- frequency_setting maps directly to frequency in kHz; keep at 100 for exact 100 kHz target.
- At gain_setting=0.98, measured Vpp=2.975.
Assuming near-linear Vpp vs gain, new gain = 0.98 * (2.6 / 2.975) = 0.8565.
Updated params:
- frequency_setting=100
- gain_setting=0.8565
If next iteration still misses slightly, refine gain by multiplying current gain by (2.6 / measured_vpp).
