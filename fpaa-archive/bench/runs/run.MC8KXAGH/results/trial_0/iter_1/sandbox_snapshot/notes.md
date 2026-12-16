Iteration 1: Tuned circuit based on measured original behavior.
Assumptions from feedback: oscillator frequency tracks frequency_setting directly in kHz; Vpp scales approximately linearly with gain_setting.
Changed frequency_setting 80 -> 100.
Changed gain_setting 1.25 -> 0.9531 using 1.25 * 2.6 / 3.409375.
If still off next iteration, keep freq near 100 and refine gain using measured_Vpp ratio.
