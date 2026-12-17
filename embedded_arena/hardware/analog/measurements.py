# File: measurements.py
# Purpose: Derive voltage statistics and dominant frequency from sampled traces.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

import numpy as np


def calculate_peak_to_peak(voltage: np.ndarray) -> float:
    """Return the full sample range in volts. An empty voltage array raises ValueError."""
    return float(np.max(voltage) -np.min(voltage))


def calculate_amplitude(voltage: np.ndarray) -> float:
    """Return half the voltage range in volts, independent of the DC offset."""
    return calculate_peak_to_peak(voltage) / 2


def calculate_offset(voltage: np.ndarray) -> float:
    """Return the arithmetic mean of voltage samples in volts."""
    return float(np.mean(voltage))


def calculate_rms(voltage: np.ndarray) -> float:
    """Return the root mean square voltage including any DC component."""
    return np.sqrt(np.mean(np.square(voltage)))


def calculate_frequency(
    time: np.ndarray,
    voltage: np.ndarray
) -> float:
    """Return the strongest non-DC FFT bin in hertz for uniformly spaced time samples in
    seconds and matching voltages. The caller must validate spacing and supply at least
    two samples.
    """
    # Remove the DC component before ranking the positive-frequency bins.
    signal = voltage - calculate_offset(voltage)
    spectrum = np.fft.rfft(signal)
    magnitude = np.abs(spectrum)
    dt = np.mean(np.diff(time))  # Seconds per sample for the real FFT grid.
    frequencies = np.fft.rfftfreq(len(signal), d=dt)
    # Skip bin zero and restore its index offset when selecting the frequency.
    index = np.argmax(magnitude[1:]) + 1
    frequency = frequencies[index]
    return frequency

def calculate_spectrum(time, voltage):
    """Reserve spectrum analysis for time and voltage. This placeholder returns None."""
    pass

def calculate_snr(time, voltage):
    """Reserve signal-to-noise ratio analysis for time and voltage. This placeholder returns
    None.
    """
    pass

def calculate_thd(time, voltage):
    """Reserve harmonic distortion analysis for time and voltage. This placeholder returns
    None.
    """
    pass

def calculate_noise_rms(voltage, reference):
    """Reserve residual noise analysis for voltage and reference. This placeholder returns
    None.
    """
    pass

def calculate_waveform_error(voltage, reference):
    """Reserve waveform error analysis for voltage and reference. This placeholder returns
    None.
    """
    pass

def calculate_delay(time, input_voltage, output_voltage):
    """Reserve inter-channel delay analysis for time and input_voltage and output_voltage.
    This placeholder returns None.
    """
    pass

def detect_clipping(voltage):
    """Reserve clipping analysis for voltage. This placeholder returns None."""
    pass

def detect_spikes(voltage):
    """Reserve spike analysis for voltage. This placeholder returns None."""
    pass