# AnalogArena development checkpoint

**December 2, 2026.** Stage 1 is under development. This checkpoint separates
working code, mocked coverage, reported bench results, and remaining work.

## Project objective

Extend EmbeddedArena to support autonomous analog circuit debugging using
physical hardware feedback. Stage 1 focuses on programming a circuit,
acquiring real waveforms, and evaluating basic measurements. Long-term goals
include analog performance optimization, SPICE-assisted verification, circuit
topology, power and resource optimization, autonomous circuit synthesis, and a
potential independent Linux-native FPAA compiler.

## Hardware and software environment

- Ubuntu development laptop running EmbeddedArena and instrument drivers.
- Raspberry Pi 5 running Raspberry Pi OS with an Okika PiKa FPAA HAT.
- Siglent SDS804X HD oscilloscope and Siglent SDG1022X function generator.
- USBTMC for lab instruments. Ethernet remains available in both drivers.
- OpenSSH between Ubuntu and Raspberry Pi, using key authentication and verified
  host keys.
- Bench Python environment recorded as Python 3.14, NumPy 2.5.5, PyVISA
  1.16.2, pyvisa-py 0.8.1, and PyUSB 1.3.1. The Ubuntu checkout environment
  has Python 3.14.4 and those package versions. EmbeddedArena requires
  Python 3.10 or newer. USB also requires the Linux libusb runtime. Ethernet
  uses standard library sockets. The Pi uses `spidev` and a board-compatible
  `RPi.GPIO` implementation. [USBTMC setup](instrument-usbtmc.md)

## Implementation and verification status

| Area | Checkpoint status |
| --- | --- |
| Reference inspection | EmbeddedArena architecture, Okika PiKaPy, and FPAASonar sources inspected. |
| PiKa driver | Primary AHF validation and programming, GPIO status, cleanup, and Pi 5 remapped chip select implemented and mocked. The modified official script passed physical configuration. Custom driver bench validation remains pending. |
| Oscilloscope | SDS804X HD driver, USBTMC and Ethernet, and synchronized multi-channel acquisition implemented. USB identification and single-channel acquisition passed physically. Multi-channel timing remains mock-verified. |
| USB waveform transfer | Length-driven continuation after early VISA completion and bounded scope payloads implemented. A 10-million-sample USB capture passed physically. |
| Function generator | SDG1022X driver with USBTMC and Ethernet, waveform settings, readback, output control, and prototype limits implemented and mocked. Physical verification remains pending. |
| Measurements | Human-developed frequency, amplitude, peak-to-peak, RMS, and DC offset functions verified on the probe compensation signal. Advanced analysis is postponed. |
| Remote FPAA | SSH transfer and programming, structured status, and exclusive sessions implemented. Eight mocked tests cover the client and worker. Deployment and physical validation remain pending. |

The prior USBTMC milestone passed **46 mocked tests**. The current checkpoint
passed **54 mocked tests**, including the eight remote-controller tests. The
checkpoint run used no live hardware.

## Raspberry Pi 5 configuration and bench result

Replace `dtparam=spi=on` in `/boot/firmware/config.txt` with the following
overlay and reboot.

```ini
dtoverlay=spi0-1cs,cs0_pin=7
```

Linux drives the unused automatic chip select on BCM GPIO 7. The PiKa driver
manually drives the actual FPAA chip select on BCM GPIO 8. Setting
`spi.no_cs=True` raised `OSError 22` on this Pi 5. Remapped mode leaves
automatic chip select enabled on GPIO 7.

The modified official Okika script `spitest_pi5.py` transferred all 445
bytes of `4osc.ahf`. Post-programming status was **ERR_B = 1, ACTIVATE = 1,
CFGFLG_B = 1**. The modified script was run on the Pi and is outside this
checkpoint. Use the copy from the bench setup to repeat the official test.

```bash
# On the Pi, from the bench directory containing both files.
python3 spitest_pi5.py
```

The next custom-driver test uses the same file and board with the remapped
mode. Keep its prompt open while recording the GPIO status and waveform.

```bash
# On the Pi, from the EmbeddedArena checkout with pikapy beside it.
PYTHONPATH=. python3 examples/load_pika_configuration.py \
  --chip-select-mode remapped ../pikapy/4osc.ahf
```

See [PiKa setup and local API](pika-fpaa.md) and
[SSH deployment](remote-pika.md).

## Physical SDS804X HD verification and reproduction

The scope enumerated as USB vendor `f4ec`, product `1017`, with Linux device
node `/dev/usbtmc0` and firmware `4.8.12.1.1.6.5`. On Ubuntu, udev grants
the `plugdev` group access without sudo. Native Linux identification,
PyVISA discovery, custom driver identification, and binary acquisition all
passed. The binary transfer fix was exercised with a successful
10-million-sample capture.

On a new Ubuntu host, configure device-specific udev rules for both the
kernel USBTMC character node and the raw USB node used by PyUSB. These are
equivalent rules for the recorded vendor/product and group.

```udev
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="f4ec", ATTR{idProduct}=="1017", GROUP="plugdev", MODE="0660"
KERNEL=="usbtmc[0-9]*", ATTRS{idVendor}=="f4ec", ATTRS{idProduct}=="1017", GROUP="plugdev", MODE="0660"
```

Save them under `/etc/udev/rules.d/`, run
`sudo udevadm control --reload-rules`, reconnect the scope, and confirm
`id -nG` includes `plugdev`. Use a fresh login if group membership changed.
From the EmbeddedArena checkout, activate the existing virtual environment
or provision the dependencies with `python -m pip install '.[usbtmc]'`.

```bash
lsusb -d f4ec:1017
ls -l /dev/usbtmc0
python - <<'PY'
import os

fd = os.open("/dev/usbtmc0", os.O_RDWR)
try:
    os.write(fd, b"*IDN?\n")
    print(os.read(fd, 4096).decode().strip())
finally:
    os.close(fd)
PY
PYTHONPATH=. python examples/check_sds804x.py --list-usb
read -r -p 'Paste the full SDS804X HD VISA resource: ' SCOPE_USB
export SCOPE_USB
PYTHONPATH=. python - <<'PY'
import os
from embedded_arena.hardware.analog.sds804x import SDS804XDriver

with SDS804XDriver(usb_resource=os.environ["SCOPE_USB"], timeout=20) as scope:
    print(scope.identify())
PY
```

Close the native session before using PyVISA. Connect CH1 to the probe
compensation signal and confirm probe attenuation. To reproduce the binary
transfer with 10 million points, select the scope memory depth/timebase
combination that yields 10 million samples and confirm the count in the
example output. The checkpoint record has the sample count and measurements,
with no saved scope setup or raw trace for exact decimal reproduction.

```bash
PYTHONPATH=. python examples/check_sds804x.py --usb "$SCOPE_USB" \
  --channels 1 --timeout 20 --volts-per-div 1 \
  --seconds-per-div 0.001 --trigger-level 1.5
```

Adjust the example's timebase if needed to preserve the desired record length
on the scope. To capture CH1 and run the existing basic measurement functions
on the resulting arrays, use the following command.

```bash
PYTHONPATH=. python - <<'PY'
import os
from embedded_arena.hardware.analog import measurements as m
from embedded_arena.hardware.analog.sds804x import SDS804XDriver

with SDS804XDriver(usb_resource=os.environ["SCOPE_USB"], timeout=20) as scope:
    scope.configure_channel(1, enabled=True, coupling="DC", volts_per_div=1)
    scope.set_timebase(1e-3)
    scope.configure_edge_trigger(1, level=1.5)
    wave = scope.read_waveform(1, trigger_timeout=10)

print("Samples:", wave.sample_count, "sample interval (s):", wave.sample_interval)
print("Frequency (Hz):", m.calculate_frequency(wave.time, wave.voltage))
print("Amplitude (V):", m.calculate_amplitude(wave.voltage))
print("Peak-to-peak (V):", m.calculate_peak_to_peak(wave.voltage))
print("RMS (V):", m.calculate_rms(wave.voltage))
print("DC offset (V):", m.calculate_offset(wave.voltage))
PY
```

For the FPAA capture, use the same workflow with the output wiring described
below and set `scope.set_timebase(5e-6)` for approximately 50 µs across the
display. Confirm approximately 2 GSa/s and 100,000 samples in the setup and
capture metadata. These settings target the recorded acquisition window.

## Recorded waveform measurements

| Measurement | Scope probe compensation | FPAA1 output |
| --- | ---: | ---: |
| Python FFT frequency | 1000.000028 Hz | 160000.004525 Hz |
| Amplitude | 1.519208 V | 1.641250 V |
| Peak-to-peak | 3.038417 V | 3.282500 V |
| RMS | 2.114665 V | 1.900195 V |
| DC offset | 1.498231 V | 1.546283 V |

The probe compensation results are consistent with an approximately 1 kHz,
3 Vpp square wave. For FPAA1, the scope was connected to IO5P at physical
header pin 12, with ground at pin 14. The nominal output frequency was
150 kHz and the scope displayed approximately 151 kHz. The capture had
100,000 samples at approximately 2 GSa/s, covering 50 µs. The FFT bin
spacing was 20 kHz. The Python dominant-bin estimate near 160 kHz is
consistent with that resolution. Treat the difference as a measurement
resolution limit. The current measurements are sufficient for the initial
prototype and further signal processing improvements are postponed.

## Repository layout and checkpoint contents

The EmbeddedArena checkout is `embedded-arena/`, beside the reference
repositories `pikapy/` and `FPAASonar/`. The checkpoint changes belong
only to EmbeddedArena.

| Path within EmbeddedArena | Contents |
| --- | --- |
| `embedded_arena/hardware/analog/` | Instrument drivers, shared TCP SCPI framing, USBTMC transport, and the human-developed `measurements.py`. |
| `embedded_arena/hardware/analog/fpaa/` | AHF parser, local driver and SPI/GPIO transport, exceptions, and SSH worker/controller. |
| `examples/` | `load_pika_configuration.py`, `check_sds804x.py`, and `check_sdg1022x.py`. |
| `tests/` | `test_pika.py`, `test_remote_pika.py`, `test_sds804x.py`, `test_sdg1022x.py`, and `test_usbtmc.py`. |
| `docs/` | This checkpoint and the local PiKa, remote PiKa, SDS804X, SDG1022X, and Linux USBTMC guides. |
| `pyproject.toml` | Optional `usbtmc` dependency group. |

Run the mocked suite from the EmbeddedArena checkout root.

```bash
python -m unittest discover -s tests -v
```

### Public Python interfaces

- `fpaa.PiKaDriver` supports `connect()`, `reset()`,
  `load_configuration(path)`, `get_status()`, and `close()`.
  Configuration and status return `PiKaStatus` with `cfgflg_b`,
  `activate`, and `err_b`. `fpaa.read_ahf(path)` returns the decoded
  payload bytes.
- `fpaa.remote.RemotePiKaController` supports `connect()`,
  `load_configuration(path)`, `get_status()`, and `close()`. Use one
  context through the full measurement window. Remote errors include
  `RemotePiKaError` and `RemotePiKaTimeout`.
- `sds804x.SDS804XDriver` supports `connect()`, `close()`, `identify()`,
  `configure_channel()`, `set_timebase()`, `configure_edge_trigger()`,
  `measure()`, `read_waveform()`, and `read_waveforms()`.
  `Waveform.time` and `Waveform.voltage` are matching
  one-dimensional NumPy float64 arrays in seconds and volts. Records
  expose channel, sample interval/count, and acquisition ID.
- `sdg1022x.SDG1022XDriver` supports `connect()`, `close()`,
  `identify()`, `configure_waveform()` returning `WaveformSettings`,
  `enable_output()`, `disable_output()`, and `output_enabled()`.
  Both instrument drivers accept an Ethernet host or `usb_resource`.
- `usbtmc.discover_usbtmc()` returns the available USB VISA INSTR names.
- `measurements.py` exposes `calculate_frequency(time, voltage)`,
  `calculate_amplitude(voltage)`, `calculate_peak_to_peak(voltage)`,
  `calculate_rms(voltage)`, and `calculate_offset(voltage)`.

## Remaining work from this checkpoint

The [December 15 checklist](analog-demo-checklist.md) supersedes this checkpoint’s work order. B owns the Pi and FPAA checks below. A owns instrument verification and Embedded Arena work. After initial independent bring-up, both developers share compiler investigation and implementation, final integration, physical experiments, debugging, and the December 15 demonstration.

1. Physically validate the custom `PiKaDriver` in remapped mode. Load
   `4osc.ahf` with the Pi example above, confirm all three status lines,
   and compare the FPAA1 waveform with the official-script result before
   leaving the context.
2. Deploy and physically validate the SSH programming and status controller.
   The implementation and mocked tests are already in this checkpoint. Check
   that the board remains active during scope capture inside one SSH session.
3. Physically verify the SDG1022X using the low-amplitude Hi-Z bench example.
   [SDG1022X setup](sdg1022x.md)
4. Combine FPAA programming and waveform acquisition into one automated
   experiment.
5. Prepare a circuit-specific dynamic parameter modification interface.
6. Integrate analog experiments with EmbeddedArena checks.
7. Demonstrate autonomous analog circuit debugging.

Known limits include first-pass AHF format/header validation, sampled
GPIO status that can miss short error pulses, and provisional generator
output limits. Bench checks remain open for generator output levels and
shutdown, custom PiKa programming, SSH session behavior, and synchronized
multi-channel timing. The scope has a native Linux text identification
result. Native Linux binary acquisition and a native driver transport
remain unverified. Advanced waveform diagnostics, SPICE, and power/resource optimization are outside the December 15 demo scope.
