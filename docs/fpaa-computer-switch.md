# FPAA demo — switching computers and resetting the bench

Assumes a Windows computer with WSL2 Ubuntu, the existing Raspberry Pi and PiKa, and the same Siglent SDS804X HD. The tested project revision was `fpaa-native-integration` at `4e35eb1`. Keep the working computer available until the replacement passes the checks. If only the presentation screen changes, using the working computer with the projector avoids a full migration.

## 1. Before leaving the working computer

- [ ] If the demo is holding a passing waveform, press **Ctrl+C once in its terminal**, wait for “Releasing the FPAA.” and the shell prompt. Leave the Pi running.
- [ ] Note the Pi's reachable hostname or IP, SSH username and remote Python path. The tested interpreter was `/home/jason/.venv/bin/python`. Record the Pi host-key fingerprint from a trusted console for the new SSH client.
- [ ] Keep access to the AD2 installer, licensing, CAM library, Git repository, authorized OpenAI API key and Pi SSH account. Never put secrets in Git or the presentation.
- [ ] Copy this checklist and any other uncommitted docs separately. A new clone only includes committed files. For an offline presentation backup, copy the passing run's `terminal.log`, `results/summary.json` and `results/trial_0/` from `~/.local/state/embedded-arena/fpaa-live/runs/run.ugue2fSA/` privately. Review logs for sensitive information before showing them.
- [ ] In Windows PowerShell run `usbipd list`. If the Siglent is attached, run `usbipd detach --busid BUSID` using its current bus ID. Move the scope USB cable to the new PC. Leave the analog probe, common ground and PiKa wiring intact.
- [ ] Recreate the Python virtual environment, SSH authentication and machine-specific paths on the new host. Leave old compiler jobs, recovery markers and lock files on their original host.

## 2. Windows prerequisites

Use an administrator PowerShell for installation as needed. Skip already installed components.

```powershell
wsl --list --verbose
wsl --install -d Ubuntu-24.04
winget install --exact --id dorssel.usbipd-win
```

Complete the Windows restart and Ubuntu user setup if prompted. Check `wsl --list --verbose` shows version 2. Keep Ubuntu running while attaching USB devices.

Install and license **AnadigmDesigner2 2.8.0.10** and its AN231E04 CAM library under the demo Windows account. Confirm the OscillatorSine and GainInv CAMs are available. Complete any first-run dialogs and close the design normally. Check COM registration from Windows PowerShell:

```powershell
[bool][Type]::GetTypeFromProgID('AnadigmDesigner2.Application')
Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue
```

Expect True for COM. Registration alone does not prove a successful export. Avoid force-closing AD2 processes or unsaved designs. If you cannot install or license AD2, use the original computer.

## 3. Ubuntu setup

Run in WSL Ubuntu. Use either Docker Desktop with integration enabled for this Ubuntu distribution or the Ubuntu Docker Engine below. Skip Engine installation if Docker Desktop already provides a working `docker ps`.

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip openssh-client usbutils libusb-1.0-0 build-essential pkg-config
# Only if using Ubuntu Docker Engine
sudo apt install -y docker.io
sudo systemctl enable --now docker
sudo usermod -aG docker,plugdev "$(id -un)"
```

Start a fresh login to pick up group membership. Docker group membership grants powerful host access. With Docker Desktop, check `id` for plugdev membership and add only that group if needed. Check `docker ps` as the regular user.

```bash
mkdir -p ~/project
cd ~/project
git clone --branch fpaa-native-integration https://github.com/Shikun-Jason-Hu/embedded-arena.git embedded-arena-fpaa
cd embedded-arena-fpaa
git log -1 --oneline
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip setuptools wheel
python -m pip install -e '.[providers,usbtmc,dev]'
python -m pytest -q tests
```

Check the revision against the tested commit. If the remote branch has advanced, review the changes before relying on this procedure. Keep the repo in the WSL home directory. Stage the trusted compiler and its writable jobs directory on a Windows drive using the current Windows account:

```bash
win_profile=$(powershell.exe -NoProfile -NonInteractive -Command '$env:USERPROFILE' | tr -d '\r')
shared="$(wslpath -u "$win_profile")/EmbeddedArena/FPAA"
mkdir -p "$shared/jobs"
cp -n scripts/windows/compile_an231e04.ps1 "$shared/"
cmp scripts/windows/compile_an231e04.ps1 "$shared/compile_an231e04.ps1"
printf 'ANALOG_DEMO_SCRIPT=%s/compile_an231e04.ps1\nANALOG_DEMO_JOB_ROOT=%s/jobs\n' "$shared" "$shared"
```

Use the two printed values in step 6. If `cmp` reports differences, resolve which deployed script to use before continuing. The compiler requires Windows drive paths through `wslpath -w`.

**Prepare Docker before the talk.** The first sandbox image build downloads dependencies including CPU PyTorch. It can take several minutes. This optional warm-up creates an isolated temporary workspace and builds the default image with no LLM request or bench access.

```bash
.venv/bin/python - <<'PY'
from tempfile import TemporaryDirectory
from pathlib import Path
from embedded_arena.sandbox.sandbox import Sandbox
with TemporaryDirectory() as base:
    box = Sandbox(sandbox_path=str(Path(base) / "sandbox"), network_access=False)
    print(box.run(["python", "-V"]))
PY
```

## 4. Reconnect the existing Raspberry Pi

Put the PC and Pi on a network where they can reach one another. Campus guest Wi-Fi can block device-to-device traffic. Replace `PI_HOST` below. Use the existing authorized SSH account. The new WSL installation needs its own login credentials.

```bash
PI='jason@PI_HOST'
ssh "$PI" hostname
```

Verify the server fingerprint against the trusted Pi before accepting it. If you need a new key, create one only if the destination does not already exist. Install its public key using an authorized login or the Pi console. Use an SSH agent for a passphrase-protected key.

```bash
test -e ~/.ssh/id_ed25519 || ssh-keygen -t ed25519
ssh-copy-id -i ~/.ssh/id_ed25519.pub "$PI"
```

Verify the exact noninteractive access used by Arena:

```bash
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$PI" \
  '/home/jason/.venv/bin/python -c "import spidev, RPi.GPIO, embedded_arena.hardware.analog.fpaa.remote" &&
   test -r /dev/spidev0.0 && test -w /dev/spidev0.0 &&
   test -f /run/lock/analogarena-pika.lock &&
   flock -n /run/lock/analogarena-pika.lock echo board-free'
```

Expect `board-free`. This briefly checks the lock without programming the board. If the Pi is unchanged, keep its worker, GPIO settings and SPI overlay. If replacing the Pi too, follow [PiKa setup](pika-fpaa.md) and [remote worker deployment](remote-pika.md). The tested Pi uses remapped SPI CS0 on BCM 7, GPIO-controlled BCM 8 and a persistent worker lock provisioned under `/run/lock`.

## 5. Reconnect the Siglent

In Windows administrator PowerShell identify the **SDS804XHD** with USB ID `f4ec:1017`. Replace `BUSID` with its current ID. The old PC's `1-3` may differ.

```powershell
usbipd list
# Only if the device is Not shared
usbipd bind --busid BUSID
# When Shared but not Attached
usbipd attach --wsl --busid BUSID
usbipd list
```

In WSL, from the repo root:

```bash
lsusb -d f4ec:1017
.venv/bin/python -c 'from embedded_arena.hardware.analog.usbtmc import discover_usbtmc; print(discover_usbtmc())'
```

Use the VISA resource for the connected scope. The same scope previously used the resource in step 6. If discovery fails, check USB attachment and permissions. The launcher can temporarily adjust the device group for plugdev members on WSL. Do not run the entire experiment with sudo.

- [ ] Confirm the mechanical probe switch is at **1×** and the probe is connected to CH1, PiKa J10 `FPAA0_O1P_TP`, and the existing common ground.
- [ ] The launcher sets CH1 to 1×, DC, 1 MΩ, 0.5 V/div, −1.5 V offset, 100 µs/div and a rising 1.5 V trigger. No scope factory reset is needed.

## 6. Set the new host environment

In the repository root, create a private `.env` if absent. Edit the existing entries. Replace the key and placeholders locally. Do not paste secrets into a terminal history or screen-share the file.

```bash
umask 077
test -e .env || cp .env.example .env
chmod 600 .env
nano .env
```

```dotenv
OPENAI_API_KEY=YOUR_AUTHORIZED_KEY
ANALOG_DEMO_PS=/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe
ANALOG_DEMO_SCRIPT=/mnt/c/Users/WINDOWS_USER/EmbeddedArena/FPAA/compile_an231e04.ps1
ANALOG_DEMO_JOB_ROOT=/mnt/c/Users/WINDOWS_USER/EmbeddedArena/FPAA/jobs
ANALOG_DEMO_PI=jason@PI_HOST
ANALOG_DEMO_PI_PYTHON=/home/jason/.venv/bin/python
ANALOG_DEMO_SCOPE_USB=USB0::62700::4119::SDS08A0XA07425::0::INSTR
ANALOG_DEMO_SCOPE_HOST=
```

Use the actual paths printed in step 3 and the verified SSH destination and VISA resource. The original computer's generated compiler directory and Windows username are machine-specific.

## 7. Verify and launch

```bash
cd ~/project/embedded-arena-fpaa
docker ps
bash scripts/run_fpaa_demo.sh --check-config
```

Expect the Siglent identity, CH1 settings and a successful preflight. This configures the scope but makes no model request, compiles no circuit and does not test Pi programming. The separate SSH and COM checks matter. Only a real run validates the entire new host.

**Paid live command** — use once when ready:

```bash
bash scripts/run_fpaa_demo.sh
```

One trial starts from the original circuit, uses GPT-5.4 low reasoning, allows up to five iterations and holds a pass. Record the printed run directory. Results default to `~/.local/state/embedded-arena/fpaa-live/runs/run.XXXXXXXX/`.

## 8. Reset between demonstrations

1. **Release the board.** In the holding terminal press Ctrl+C once. Wait for the release message and shell prompt. The worker closes SPI, releases GPIO and drops its lock. The previous passing waveform can disappear. Recheck `board-free` using step 4. Never delete the lock file to bypass another controller.
2. **Reset the trial.** A fresh launcher invocation creates a new workspace and copies `data/analog/oscillator-demo-buggy.json` as `circuit.json`. Default Fo is 80 kHz and gain is 1.25. Do not edit the sandbox, delete previous results or run a destructive Git reset. To inspect local changes use `git diff 4e35eb1 -- data/analog/oscillator-demo-buggy.json data/analog/oscillator-demo-profile.json configs/benchmarks/analog/pika/oscillator/hil.yaml`.
3. **Understand the physical reset.** Ctrl+C releases the hardware. It does not reload the 80 kHz design. The first GPT submission comes before the next baseline measurement. During programming, `PiKaDriver.load_configuration()` resets the board before sending the new AHF.
4. **Restore the scope connection.** After a USB reconnect or WSL restart, check `usbipd list` and reattach if Shared. Rerun `bash scripts/run_fpaa_demo.sh --check-config` to reapply and verify the scope settings without starting a paid trial.
5. **If interrupted unexpectedly**, inspect the owning terminal, Pi worker and lock before trying again. For AD2 recovery errors, preserve the job directory and `~/.local/state/embedded-arena/analog-demo/recovery-required.json` if present. Review its job path, logs and process ownership. Do not force-close AD2 or remove recovery markers blindly.
6. **If moving back**, release the new controller, detach the scope from the new PC, reconnect it to the original PC, repeat USB attachment and preflight there. Keep the original host's own environment and SSH configuration.

### Quick failure guide

| Symptom | First action |
|---|---|
| Scope missing after restart | Run Windows `usbipd list`, attach the current bus ID and confirm WSL `lsusb` |
| Scope reports amplitudes off by about tenfold | Confirm both the physical probe switch and CH1 menu are 1× |
| SSH asks for a password or host verification | Resolve authentication and verify the fingerprint before using batch mode |
| Board busy | Release the existing session from its terminal. Do not launch a second controller |
| COM check is False | Check the AD2 installation, license and registration under the demo Windows account |
| Docker build is slow | Warm the image before presenting. Installing the Python virtual environment alone does not build it |
| New PC cannot be qualified in time | Use the working original PC or clearly label the saved run as historical |
