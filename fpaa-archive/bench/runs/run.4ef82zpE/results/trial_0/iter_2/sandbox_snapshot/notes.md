Iteration 2:
- Last feedback: frequency_setting=100 gave ~100 kHz exactly; keep at 100.
- Last feedback: gain_setting=0.956 gave 2.9052083333333334 Vpp, still high.
- Assuming near-linear Vpp vs gain, updated gain using formula new_gain = current_gain * 2.6 / measured_vpp.
- Computation: 0.956 * 2.6 / 2.9052083333333334 = 0.85556, rounded to 0.856.
- Updated circuit.json to frequency_setting=100 and gain_setting=0.856.
- If still high next iteration, multiply gain again by 2.6/measured_vpp; if low, same formula also corrects upward.
