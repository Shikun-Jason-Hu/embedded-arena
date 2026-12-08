# Siglent USBTMC setup on Linux

Connect the laptop to the instrument's USB **Device** port with a data
cable. The USB Host port for flash drives serves a different purpose.
Use the instrument's USBTMC/USBTMC-compatible device mode if its setup
menu offers a choice.

## Dependencies and permissions

Use Python 3.10 or newer. From the checkout root, install EmbeddedArena
with the optional USB dependencies into your virtual environment.

```bash
python -m pip install '.[usbtmc]'
```

The extra installs PyVISA, pyvisa-py, and PyUSB. PyUSB also needs the
system libusb runtime. On Ubuntu/Debian the package is `libusb-1.0-0`.
The driver selects `ResourceManager("@py")`, so NI-VISA is unnecessary.
Run `pyvisa-info` to check USB INSTR support. Scope waveform arrays
also require NumPy, which is an EmbeddedArena dependency.
[PyVISA-py installation guide](https://pyvisa.readthedocs.io/projects/pyvisa-py/en/stable/installation.html)

If discovery is empty or opening the device reports access denied, use
`lsusb` to find each instrument's vendor and product IDs. PyUSB opens
`/dev/bus/usb` device nodes. For a local desktop session, add one rule
per instrument in `/etc/udev/rules.d/70-analogarena-usbtmc.rules`,
replacing `vvvv` and `pppp` with the lowercase four-digit IDs from
`lsusb`.

```udev
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="vvvv", ATTR{idProduct}=="pppp", TAG+="uaccess"
```

For a headless host or SSH session, use a dedicated group and replace
`TAG+="uaccess"` with `GROUP="usbtmc", MODE="0660"`. Create the group,
add the intended user, and start a new login session for group membership
to take effect. Reload with `sudo udevadm control --reload-rules`, then
unplug and reconnect the instrument. Close other instrument clients if
libusb reports the interface is busy.

## Discovery and connection

```bash
PYTHONPATH=. python3 examples/check_sds804x.py --list-usb
PYTHONPATH=. python3 examples/check_sdg1022x.py --list-usb
```

Both commands list USBTMC VISA resource names for any attached instrument.
Copy the whole name, including its serial number and `::INSTR` suffix, into
`--usb 'RESOURCE'`. Discovery does not send `*IDN?`. The selected
instrument is identified when running the corresponding example.

In Python, import `discover_usbtmc()` from
`embedded_arena.hardware.analog.usbtmc` and pass a returned resource as
`usb_resource=...` to `SDS804XDriver` or `SDG1022XDriver`. Pass an IP
address as the positional `host` for Ethernet. Use exactly one connection
target. Both drivers have the same commands, waveform results, and output
limits over either transport.

The USB backend sends LF-terminated commands and disables read termination
by character so that CR and LF bytes inside binary samples remain data.
It requests enough space for the planned block, then uses the SCPI length
header to continue reading if VISA reports completion early. Continuation
reads use the original response and never resend the query. A payload
can be followed by zero or more CR/LF bytes. The scope limits each USB
waveform payload to 256 KiB and combines slices from the same stopped
acquisition. The instrument's own per-query limit also applies.
The driver `timeout` and example `--timeout` are in seconds and are
converted to milliseconds for VISA. Increase the I/O timeout for long
waveform transfers if needed. An I/O or framing failure closes the affected
session. Reconnect before continuing. If a generator was enabled when
communication was lost, check its output state at the front panel.

The transport is mock-tested. Bench testing still needs to confirm Linux
permissions and interface claiming, resource names, firmware end-of-message
behavior for both instruments, and longer waveform transfers.
