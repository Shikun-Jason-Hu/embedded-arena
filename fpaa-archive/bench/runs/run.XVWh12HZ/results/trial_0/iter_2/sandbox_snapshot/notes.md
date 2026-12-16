Iteration 2 changes: kept frequency_setting at 100 because measured frequency was essentially exact (99999.9988 Hz).
Reduced gain_setting from 0.94 to 0.85 to lower Vpp from 2.871875 V toward 2.6 V.
Used proportional estimate: new_gain ≈ 0.94 * (2.6 / 2.871875) = 0.8509, rounded to 0.85.
If next iteration still fails on Vpp, adjust gain proportionally again using measured Vpp. Frequency likely should remain 100 unless feedback changes.
