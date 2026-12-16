Iteration 1: Tuned circuit.json using feedback.
Assumptions from iteration 0 measurement:
- Frequency tracks frequency_setting directly in kHz, so changed 80 -> 100.
- Vpp scales roughly linearly with gain_setting. From 3.3197916667 Vpp at gain 1.25, target 2.6 V implies gain about 1.25*(2.6/3.3197916667)=0.979.
Updated params:
- frequency_setting=100
- gain_setting=0.98
If next iteration still fails, keep frequency near 100 and adjust gain by ratio target_vpp/measured_vpp.
