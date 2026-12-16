Iteration 2: Kept frequency_setting=100 since measured frequency was essentially exact. Retuned gain from 0.955 to 0.696 using a linear fit from two feedback points:
- gain 1.25 -> Vpp 3.4041666667
- gain 0.955 -> Vpp 2.9760416667
This implies Vpp ~= 1.59008 + 1.45127*gain, so for target 2.6 Vpp choose gain ~= 0.6959.
Updated circuit.json to frequency_setting=100, gain_setting=0.696.
If next feedback is still outside 2.4-2.8 Vpp, refine gain using latest measured point; frequency likely needs no change.
