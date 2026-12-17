# Waveform measurements for the FPAA benchmark.
# Author: Shikun Jason Hu
# Date: December 16, 2026

import numpy as np


def calculate_peak_to_peak(voltage: np.ndarray) -> float:
    """Return the full voltage range in volts, including any sample outliers.

    Empty input raises ValueError.
    """
    return float(np.max(voltage) -np.min(voltage))


def calculate_amplitude(voltage: np.ndarray) -> float:
    """Return half the peak-to-peak voltage range in volts.

    Empty input raises ValueError.
    """
    return calculate_peak_to_peak(voltage) / 2


def calculate_offset(voltage: np.ndarray) -> float:
    """Return the arithmetic mean of the voltage samples in volts."""
    return float(np.mean(voltage))


def calculate_rms(voltage: np.ndarray) -> float:
    """Return the RMS of voltage samples in volts, including the DC component."""
    return np.sqrt(np.mean(np.square(voltage)))


def calculate_frequency(
    time: np.ndarray,
    voltage: np.ndarray
) -> float:
    """Return the dominant non-DC frequency in Hz for uniformly spaced samples in seconds.

    Use at least two samples. An empty spectrum or missing non-DC bin raises ValueError.

    Args:
        time: Uniform sample times in seconds, one per voltage reading.
        voltage: Sample voltages in volts.
    """
    # Remove the DC bias before comparing positive-frequency magnitudes.
    signal = voltage - calculate_offset(voltage)
    spectrum = np.fft.rfft(signal)
    magnitude = np.abs(spectrum)
    dt = np.mean(np.diff(time))  # Mean sample interval in seconds.
    # Use the record length and sample interval to map FFT bins to hertz.
    frequencies = np.fft.rfftfreq(len(signal), d=dt)
    # Skip DC, then restore the bin offset for the full frequency grid.
    index = np.argmax(magnitude[1:]) + 1
    frequency = frequencies[index]
    return frequency

def calculate_spectrum(time, voltage):
    """Placeholder for spectrum estimation. Return None without using time or voltage."""
    pass

def calculate_snr(time, voltage):
    """Placeholder for signal-to-noise ratio. Return None without using time or voltage."""
    pass

def calculate_thd(time, voltage):
    """Placeholder for harmonic distortion. Return None without using time or voltage."""
    pass

def calculate_noise_rms(voltage, reference):
    """Placeholder for RMS noise. Return None without using voltage or reference."""
    pass

def calculate_waveform_error(voltage, reference):
    """Placeholder for waveform error. Return None without using voltage or reference."""
    pass

def calculate_delay(time, input_voltage, output_voltage):
    """Placeholder for inter-channel delay. Return None without using time, input_voltage or
    output_voltage.
    """
    pass

def detect_clipping(voltage):
    """Placeholder for clipping detection. Return None without using voltage."""
    pass

def detect_spikes(voltage):
    """Placeholder for spike detection. Return None without using voltage."""
    pass