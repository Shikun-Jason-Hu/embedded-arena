# Remote PiKa programming over SSH

Ubuntu runs the client and instrument drivers. The Pi runs one
`PiKaDriver(chip_select_mode="remapped")` for the life of an SSH session.
It holds SPI, GPIO, and an exclusive Linux file lock while the scope takes
measurements. Keep the remote controller open through the full measurement
window. A status read samples the GPIO inputs without resetting the board.

## Developer handoff

Developer B owns the entire computer-to-FPAA path. That includes OpenSSH on the computer, file transfer through the worker protocol, remote commands, Pi setup, SPI/GPIO, AHF programming, and status. B has physical Pi access and qualifies the existing controller before handing it off. A develops against the same callable interface using a local fake or contract fixture supplied by B.

- Import `RemotePiKaController` from `embedded_arena.hardware.analog.fpaa.remote`. The host check uses `RemotePiKaController(host, remote_python=..., timeout=...)` as a context manager, calls `load_configuration(path) -> PiKaStatus`, captures while the session remains open, and calls `get_status() -> PiKaStatus`. Exiting releases the worker and board lock.
- The input is a host-side path to an approved AHF. Status exposes the raw Boolean fields `cfgflg_b`, `activate`, and `err_b`. B documents fixture-specific expected readings and provides samples for success, configuration failure, busy board, and timeout. Recover uncertain board state before another physical attempt.
- B hands off the operator SSH alias, remote Python path, timeout and recovery behavior, approved AHF identity and digest, and verified wiring and status. Keep credentials in the operator environment. A's mock tests require only the fake and local fixtures.
- First light uses an existing board-approved AHF. B records the programming receipt or status, observed signal, and clean reconnect. A and B jointly verify waveform capture inside the open Pi session.

## Deploy

1. On the Pi, apply the remapped SPI overlay and confirm the service
   account can use SPI and GPIO. Use the same Python environment in
   which `spidev` and the board-compatible `RPi.GPIO` backend work.
   Install the current EmbeddedArena checkout into that environment.
   The Pi worker needs only the standard library and the existing PiKa
   dependencies. [PiKa setup](pika-fpaa.md)
2. Provision `/run/lock/analogarena-pika.lock` for the SSH account.
   For persistence across boots, add the following line to
   `/etc/tmpfiles.d/analogarena-pika.conf`, replacing both instances of
   `pika` with your Pi user and group, then run
   `sudo systemd-tmpfiles --create /etc/tmpfiles.d/analogarena-pika.conf`.

   ```text
   f /run/lock/analogarena-pika.lock 0600 pika pika -
   ```

   Use the same lock for all remote sessions. Leave the file in place
   while a controller may be active. Direct scripts and local PiKa calls
   bypass the worker lock, so keep them stopped during remote operation.
3. On Ubuntu, configure an OpenSSH host alias or use `user@host`.
   Verify the Pi host key and place it in your known-hosts file. Use
   SSH key authentication through an agent or your SSH configuration.
   The controller uses batch mode and strict host-key checking.
   Test SSH and the remote interpreter independently of the hardware
   using a command such as the following.

   ```bash
   ssh -o BatchMode=yes -o StrictHostKeyChecking=yes pika-pi \
     '/home/pika/.venv/bin/python -c "import embedded_arena.hardware.analog.fpaa.remote"'
   ```

   Use the same interpreter path for the controller. SSH remote command
   stdout must contain only protocol messages. Send shell startup output
   to stderr or limit it to interactive shells.

## Program and hold the board during capture

Pass a path to an AHF file you have approved for the attached board. The
client checks the format and transfer limit before sending the original file
bytes inside SSH. The worker writes them to a private temporary file and
runs the usual PiKa validation and programming sequence. The temporary
file is removed after each load.

The following example performs physical programming and oscilloscope
capture. Run it only when authorized and after setting up a valid scope
trigger and signal. Substitute your SSH alias, remote Python path, and
scope resource. An Ethernet scope connection can use its IP address instead.

```python
from dataclasses import asdict

from embedded_arena.hardware.analog.fpaa.remote import RemotePiKaController
from embedded_arena.hardware.analog.sds804x import SDS804XDriver

with RemotePiKaController(
    "pika-pi", remote_python="/home/pika/.venv/bin/python", timeout=15
) as pika:
    print(asdict(pika.load_configuration("../pikapy/4osc.ahf")))
    with SDS804XDriver(usb_resource="USB0::...::INSTR", timeout=20) as scope:
        waveform = scope.read_waveform(1)
    print(asdict(pika.get_status()))
```

## API and failure behavior

- `connect()` starts a worker and acquires its lock before opening the
  hardware. Opening a new session asserts reset, following the local
  driver's behavior. Poll the existing session for live status.
- `load_configuration(path)` returns a `PiKaStatus` snapshot with raw
  `cfgflg_b`, `activate`, and `err_b` booleans. `get_status()` returns a
  fresh snapshot. The controller serializes its requests.
- `close()` waits for the worker to release hardware and the lock.
  Context manager exit calls it automatically. Worker EOF also triggers
  cleanup. Pin levels after GPIO release depend on the board defaults.
- `RemotePiKaError.code` distinguishes a busy board, hardware error,
  configuration rejection, protocol failure, and connection failure.
  Local file validation raises `AHFError`. `RemotePiKaTimeout` indicates
  the client stopped waiting and closed its SSH process. The board may
  already have acted on an interrupted request. The lock stays held
  until the remote worker cleans up or exits. For idle network failures,
  configure SSH server keepalives if timely detection is needed.

Run mocked tests with `python3 -m unittest discover -s tests -v`.
They substitute a local worker for SSH and mock the PiKa driver. Real SSH
deployment, remote GPIO observations, and FPAA output during the capture
window still require a bench test.
