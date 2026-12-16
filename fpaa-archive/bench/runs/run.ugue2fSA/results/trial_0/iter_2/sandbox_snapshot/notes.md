Iteration 2: Frequency was already essentially perfect at setting 100 (~100000 Hz), so left frequency_setting=100.
Adjusted gain_setting from 0.9768 to 0.8720 using ratio correction from measured Vpp 2.9114583333 to target 2.6:
new_gain = 0.9768 * (2.6 / 2.9114583333) ~= 0.87196.
Assumes near-linear Vpp vs gain in this region.
If next feedback still misses, apply another gain ratio correction around current point; frequency likely needs no change.
