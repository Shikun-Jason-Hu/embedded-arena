Iteration 1:
- Used feedback from original: frequency_setting=80 produced 80 kHz, so frequency likely maps directly in kHz.
- Used feedback from original: gain_setting=1.25 produced 3.401041666666667 Vpp.
- Estimated linear Vpp vs gain. Target 2.6 Vpp => new gain ~= 1.25 * 2.6 / 3.401041666666667 = 0.95556.
- Updated circuit.json to frequency_setting=100 and gain_setting=0.956.
- If next measurement is slightly off, keep frequency at 100 unless measured otherwise; adjust gain by multiplying current gain by (2.6 / measured_vpp).
