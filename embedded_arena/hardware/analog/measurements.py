# Waveform measurements for the FPAA benchmark.
# Author: Shikun Jason Hu
# Date: December 16, 2026

import numpy as np


def calculate_peak_to_peak(voltage: np.ndarray) -> float:
    """Return the full voltage range in volts, including any sample outliers."""
    return float(np.max(voltage) -np.min(voltage))


def calculate_amplitude(voltage: np.ndarray) -> float:
    return calculate_peak_to_peak(voltage) / 2


def calculate_offset(voltage: np.ndarray) -> float:
    return float(np.mean(voltage))


def calculate_rms(voltage: np.ndarray) -> float:
    return np.sqrt(np.mean(np.square(voltage)))


def calculate_frequency(
    time: np.ndarray,
    voltage: np.ndarray
) -> float:
    """Return the dominant non-DC frequency in Hz for uniformly spaced samples in seconds."""
    signal = voltage - calculate_offset(voltage)
    spectrum = np.fft.rfft(signal)
    magnitude = np.abs(spectrum)
    dt = np.mean(np.diff(time))
    frequencies = np.fft.rfftfreq(len(signal), d=dt)
    # Skip DC, then restore the bin offset for the full frequency grid.
    index = np.argmax(magnitude[1:]) + 1
    frequency = frequencies[index]
    return frequency

def calculate_spectrum(time, voltage):
    pass

def calculate_snr(time, voltage):
    pass

def calculate_thd(time, voltage):
    pass

def calculate_noise_rms(voltage, reference):
    pass

def calculate_waveform_error(voltage, reference):
    pass

def calculate_delay(time, input_voltage, output_voltage):
    pass

def detect_clipping(voltage):
    pass

def detect_spikes(voltage):
    pass