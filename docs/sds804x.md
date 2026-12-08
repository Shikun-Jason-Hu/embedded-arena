# Siglent SDS804X HD instrument driver

The driver connects to the SDS804X HD over USBTMC or raw TCP SCPI on port 5025. It uses NumPy for waveform arrays. Give the driver exclusive access to the oscilloscope while it is acquiring and reading
a record. Front-panel changes and other controllers can change the active
acquisition. The driver serializes calls from one instance.

Use Python 3.10 or newer with NumPy installed. Find the scope's IP address in
its front-panel LAN settings and put the laptop on a network that can reach
that address. From the EmbeddedArena checkout root, substitute the scope IP.

```bash
PYTHONPATH=. python3 examples/check_sds804x.py 192.0.2.10
PYTHONPATH=. python3 examples/check_sds804x.py 192.0.2.10 --channels 1 2
```

Feed a known periodic signal to the selected input or inputs and confirm the
scope's probe attenuation matches the connection. The first selected channel
is the rising-edge trigger source. Set `--trigger-level` within the signal's
voltage range and adjust `--volts-per-div` and `--seconds-per-div` as needed.
For a synchronization check, feed the same signal to both inputs. The
example prints the capture identifier, sample interval, count, and first
sample for each channel.

For USB, install the optional dependencies and set up device permissions
using the [Linux USBTMC guide](instrument-usbtmc.md). Select a resource from
the first command and substitute its full name in the second.

```bash
PYTHONPATH=. python3 examples/check_sds804x.py --list-usb
PYTHONPATH=. python3 examples/check_sds804x.py --usb 'RESOURCE' --channels 1 2
```

## Public API

| API | Behavior |
| --- | --- |
| `SDS804XDriver(host=None, usb_resource=None, port=5025, timeout=5.0, socket_factory=...)` | Creates a driver. Set the socket I/O timeout in seconds or supply a socket factory for tests. |
| `connect()`, `close()`, `with SDS804XDriver(...) as scope` | Manage the instrument connection and clean up after exceptions. |
| `identify()` | Returns the raw instrument identification string. |
| `configure_channel(channel, enabled=None, coupling=None, volts_per_div=None, offset=None)` | Sets the supplied parameters for analog channels 1 through 4. Coupling supports AC, DC, and GND. Offset is in volts. |
| `set_timebase(seconds_per_div)` | Sets the main horizontal scale. |
| `configure_edge_trigger(channel, level=..., slope="rising")` | Configures an analog edge trigger. Level is in volts. Also supports falling and alternate slopes. |
| `measure(channel, item)` | Selects and enables a simple instrument measurement and reads its numeric result. Supports PKPK, MAX, MIN, AMPL, MEAN, RMS, FREQ, and PER. |
| `read_waveform(channel, trigger_timeout=10.0)` | Runs a single triggered acquisition and returns one `Waveform`. |
| `read_waveforms(channels, trigger_timeout=10.0)` | Runs one triggered acquisition for the requested enabled channels and returns a dictionary keyed by channel. |

`SCPIError` covers communication failures and invalid instrument responses.
A failed instrument transfer or invalid message framing closes the connection. Call
`connect()` to open a fresh session. `AcquisitionTimeout` is a `SCPIError`
raised when trigger polling expires. Individual I/O calls have their own
transport timeout. The driver attempts to stop the scope after a trigger timeout.

## Acquisition and timestamps

Use the main time-domain display. The capture methods select normal sampling,
disable sequence acquisition, arm single trigger once, and poll trigger
status until the instrument reports `Stop`. They switch only the waveform
readout source as they fetch each channel from that stopped record. They check
that the scope still reports `Stop` afterward and leave the scope stopped.
Every record gets the same driver-generated `acquisition_id` for that call.
The identifier is local metadata rather than a hardware frame counter.

Each `Waveform` exposes `time` in seconds, `voltage` in volts, `channel`,
`sample_interval` in seconds, `sample_count`, and `acquisition_id`. The
arrays are one-dimensional NumPy `float64` with matching lengths. Channels
from the same acquisition share a trigger reference and have identical
timestamps when their reported origins, sample intervals, and counts agree.
The driver preserves each channel's timestamps if the descriptor fields
differ. It performs no resampling, alignment, or signal processing.

## Programming guide and verification

Siglent's [SDS800X HD Series Programming Guide, EN11G](https://www.siglent.com/wp-content/uploads/2024/09/SDS800XHD_Series_ProgrammingGuide_EN11G.pdf)
documents the connection and SCPI commands in the Common, Acquire, Channel,
Measure, Timebase, Trigger, and Waveform sections. The single-acquisition
completion check follows the guide's waveform readout example. The decoder
uses the Waveform descriptor table and the analog waveform conversion
example on printed pages 754–759 and 837–840.

- The binary block header specifies the payload length in bytes. Embedded
  line-feed bytes are preserved. The driver uses signed bytes for up to
  eight ADC bits and requests LSB-first signed words for wider acquisitions.
  Word sample codes are left-aligned and used at their transmitted scale.
- Voltage is `(code * vertical_scale / codes_per_div - vertical_offset)
  * probe_attenuation`, using the channel descriptor fields.
- Time is `trigger_delay - 5 * seconds_per_div + sample_index * sample_interval`.
  Five divisions account for half of the SDS800X HD's ten-division grid.
  The first sample can have a negative time. Chunked reads retain the
  original sample indices.

Mocked tests cover the SCPI command sequence, signed sample decoding, time
and voltage scaling, and single-capture multi-channel readout. Physical
verification remains pending for the installed firmware's TCP and waveform
responses, trigger re-arming, scaling against a known signal, and inter-channel
timing with the same signal fed to two inputs.
