# Okika PiKa FPAA programming

The driver targets the Okika PiKa Raspberry Pi HAT and the AN231E04 primary
configuration exports used by the sibling `pikapy` repository. The implementation
follows `pikapy/spitest.py` and the PiKa Quick Start supplied with it.

## Run the example on a Raspberry Pi

Use a Linux Raspberry Pi with the PiKa HAT attached. Check that
`/dev/spidev0.0` is available after boot and that your user can access SPI
and GPIO. Use Python 3.10 or newer with `spidev` and a board-compatible
`RPi.GPIO` implementation.

On the tested Raspberry Pi 5 setup, Linux reserves BCM 8 for SPI0 CS0 and
`spi.no_cs = True` raises `OSError: [Errno 22] Invalid argument`. Replace
`dtparam=spi=on` in `/boot/firmware/config.txt` with the following line and
reboot.

```ini
dtoverlay=spi0-1cs,cs0_pin=7
```

This frees BCM 8 for manual FPAA chip select. Linux still drives automatic
SPI chip select on BCM 7, which is unconnected on the PiKa HAT. Select
remapped mode explicitly from the EmbeddedArena checkout root.

```bash
PYTHONPATH=. python3 examples/load_pika_configuration.py --chip-select-mode remapped ../pikapy/4osc.ahf
```

The default `native` mode follows the original script. Enable SPI via
`raspi-config` under **Interface Options → SPI** on setups where Linux
allows manual BCM 8 control and accepts `spi.no_cs = True`. Run the same
example with `--chip-select-mode native` or omit the option.

The example prints the three sampled input levels and keeps the connection
open until you press Enter. For the supplied configuration, check that
`err_b` and `activate` read `True` and observe the expected oscillator
outputs before releasing the pins. Consult the PiKa Quick Start for output
connections. GPIO cleanup releases the clock-enable and chip-select pins.
Continued operation after cleanup depends on the board's pin defaults.

### Raspberry Pi 5 configuration-status result

The modified official Okika `spitest_pi5.py` used remapped chip select to
load all 445 bytes of `4osc.ahf` on a physical Raspberry Pi 5.
Post-configuration levels were `ERR_B = 1`, `ACTIVATE = 1`, and
`CFGFLG_B = 1`. This confirms configuration status for the remapped
setup using the official script. The EmbeddedArena driver was tested with
mocks. Analog waveform verification remains pending.

## Python API

Import the API from `embedded_arena.hardware.analog.fpaa`.

| API | Behavior |
| --- | --- |
| `PiKaDriver(chip_select_mode="native", spi_factory=None, gpio=None, sleep=time.sleep)` | Creates a driver without accessing hardware. Use `"remapped"` with the boot overlay above. Inject a zero-argument factory returning a spidev-compatible object, an RPi.GPIO-compatible object, or a delay function. |
| `connect()` | Opens SPI and claims GPIO with reset asserted. Repeated calls while connected are safe. |
| `reset()` | Enables the local clock, pulses reset, sends the zero-byte probe, and checks ERR_B. Requires an open connection. |
| `load_configuration(path)` | Validates the file, resets and probes the connected board, sends the exact decoded bytes, and returns a `PiKaStatus` snapshot. |
| `get_status()` | Samples the connected board. The immutable `PiKaStatus` exposes `cfgflg_b`, `activate`, and `err_b`. `True` means a high pin level. |
| `close()` | Attempts to close SPI and clean up every GPIO pin claimed by the driver. Repeated calls are safe. |
| `with PiKaDriver(...) as driver` | Connects on entry and closes on exit, including when the body raises. |
| `read_ahf(path)` | Performs the format checks below and returns immutable bytes without touching hardware. |

`AHFError` covers file access and validation failures. `PiKaConnectionError`
covers missing platform dependencies, connection failures, and operations
requiring an open connection. It subclasses `PiKaHardwareError`, which also
covers GPIO and SPI failures and sampled ERR_B assertions. All driver errors
subclass `FPAAError`. When calling methods outside a context manager, call
`close()` in a `finally` block. A failure after reset may leave the board
partially configured. A subsequent load starts with a fresh reset.

## Hardware and validation assumptions

- SPI bus 0, device 0, mode 0, eight bits per word, MSB first, with a requested
  speed of 32 MHz. Both modes drive BCM 8 low as in the reference. Native
  mode sets `spi.no_cs = True`. Remapped mode leaves the SPI chip-select
  setting at its default so automatic chip select drives BCM 7. SPI setup
  failures raise `PiKaConnectionError` with the underlying exception.
- BCM 26 is active-low reset, held low for 20 ms during reset and given 100 ms
  after release before the probe. BCM 14 enables the HAT's local 16 MHz
  oscillator. BCM 5 and 6 select it with both lines low.
- BCM 23, 24, and 25 are CFGFLG_B, ACTIVATE, and ERR_B inputs. The driver uses
  board-provided biasing. BCM 16–21, 12, and 13 are reserved inputs as configured
  by the reference. Use exclusive access to these pins and the SPI device.
- Each file line contains two ASCII hex digits. Validation checks the initial
  five zero bytes, sync byte D5, AN231E04 device ID, and presence of a header
  and body. Record structure, CRC and circuit semantics are outside these
  checks. The 4096-byte cap assumes the default Linux spidev buffer. The
  separate zero-byte readiness probe precedes one transfer of the entire
  payload, including its original leading zeros.
- ERR_B is sampled after the probe and immediately after the payload. A short
  error pulse can escape sampling. CFGFLG_B and ACTIVATE are reported as raw
  levels because behavior depends on the exported configuration. Pin
  multiplexing, clock and status timing, and the resulting analog waveforms
  require verification on the actual Pi and HAT.

## Extension points

`ahf.py` reads files, `pika.py` sequences programming, and `transport.py`
owns local SPI and GPIO. The SSH controller runs the driver on the Pi and
keeps the board reserved while Ubuntu measures its outputs.
[Remote PiKa deployment](remote-pika.md)

Future dynamic updates can add a separate
operation for the board's secondary-configuration protocol using the same
transport, with protocol-specific validation and without the reset used for
primary configuration.

Run the mocked tests on Ubuntu with
`python3 -m unittest discover -s tests -v`.
