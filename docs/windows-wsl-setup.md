# Embedded Arena on Windows and WSL2

Run Git, Python, experiment orchestration, the Siglent drivers, and OpenSSH in Ubuntu. Run AnadigmDesigner2 and its compiler on Windows. The Raspberry Pi 5 owns the PiKa HAT's SPI and GPIO. Keep the Linux development checkout and virtual environment on the WSL filesystem and exchange compiler files through the Windows profile.

## Reproduce the host setup

For a fresh Windows installation, use the [Microsoft WSL installation guide](https://learn.microsoft.com/en-us/windows/wsl/install). From PowerShell, check the distribution mode and WSL version.

```powershell
wsl --install -d Ubuntu-24.04
wsl --list --verbose
wsl --version
```

From the existing clone in Ubuntu, create a Linux-filesystem worktree for the analog branch. If the local branch already exists, use it in the worktree command in place of `--track -b fpaa-integration origin/fpaa-integration`. For an existing worktree, go directly to that directory.

```bash
git fetch origin
mkdir -p "$HOME/project"
git worktree add --track -b fpaa-integration \
  "$HOME/project/embedded-arena-fpaa" origin/fpaa-integration
cd "$HOME/project/embedded-arena-fpaa"
```

The original checkout stayed on `main`. The setup was verified against `origin/fpaa-integration` at `1f25dde`. The branch declares Python dependencies and extras in `pyproject.toml`.

Install Ubuntu dependencies with the normal administrator account. On this workstation Ubuntu package installation ran through the Windows WSL launcher as the distro's root user, which is independent of Windows elevation.

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-pip python3-venv python3-dev \
  git openssh-client build-essential pkg-config usbutils libusb-1.0-0 kmod docker.io
sudo systemctl enable --now docker
sudo usermod -aG docker "$(id -un)"
```

Start a new WSL login or use `newgrp docker` to apply Docker group membership to the shell. The Docker group provides root-equivalent access to the Ubuntu daemon. This workstation uses Docker Engine in Ubuntu. If using Docker Desktop instead, enable its Linux-container WSL integration for the Ubuntu distro and use one daemon for the project.

```bash
cd "$HOME/project/embedded-arena-fpaa"
python3 scripts/check_python.py
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip setuptools wheel
python -m pip install -e '.[providers,hardware,assets,usbtmc,dev]'
test -e .env || (umask 077; cp -n .env.example .env)
docker ps
```

Activate `.venv` after changing into the worktree in each new terminal. Provider credentials are needed only for live provider runs. The `hardware` and `assets` extras install the PPK2 and Hugging Face clients. The target toolchains, datasets, model weights, and Pi-side SPI/GPIO packages are provisioned separately when needed. There is no host PyTorch requirement for the analog drivers. The default Docker sandbox installs CPU PyTorch for the existing model benchmarks.

## Windows interop and FPAA compiler

On this host the exchange root is `C:\Users\stlp\EmbeddedArena\FPAA`, accessible at `/mnt/c/Users/stlp/EmbeddedArena/FPAA`. It contains `inputs` and `outputs`. Its Windows ACL allowed the workstation user, Administrators, and SYSTEM. The test below verifies transfer in both directions using a disposable directory.

```bash
powershell.exe -NoProfile -NonInteractive -Command '$PSVersionTable.PSVersion.ToString()'
win_profile=$(powershell.exe -NoProfile -NonInteractive -Command '$env:USERPROFILE' | tr -d '\r')
shared="$(wslpath -u "$win_profile")/EmbeddedArena/FPAA"
mkdir -p "$shared"/{inputs,outputs}
probe=$(mktemp -d "$shared/.interop-XXXXXXXX")
printf '%s' wsl > "$probe/from-wsl.txt"
export EA_FPAA_PROBE="$(wslpath -w "$probe")"
WSLENV="${WSLENV:+$WSLENV:}EA_FPAA_PROBE" powershell.exe -NoProfile -NonInteractive -Command '
  $ErrorActionPreference = "Stop"
  $p = $env:EA_FPAA_PROBE
  if ([IO.File]::ReadAllText((Join-Path $p "from-wsl.txt")) -ne "wsl") { throw "Read failed" }
  [IO.File]::WriteAllText((Join-Path $p "from-windows.txt"), "windows")
'
test "$(cat "$probe/from-windows.txt")" = windows
unlink "$probe/from-wsl.txt"
unlink "$probe/from-windows.txt"
rmdir "$probe"
unset EA_FPAA_PROBE
```

Install and register **AnadigmDesigner2** and the CAM library required for the AN231E04 under the Windows bench account. The vendor download leads to its FlexAnalog software license page. The Windows uninstall entries and standard installation locations revealed no Okika or Anadigm installation, and the COM ProgID was absent from both PowerShell bitnesses. Record the installer and CAM versions and paths after installation. [Okika FPAA design software](https://okikadevices.com/pages/fpaa-design-software)

The branch has investigated `AnadigmDesigner2.Application` COM automation for creating CAMs, setting parameters, wiring contacts, and exporting a single-chip primary format-0 AHF. The local compiler binaries, libraries, COM activation, and a standalone CLI remain unverified. Check the registration first from native Windows and then via WSL using the corresponding PowerShell executable. The 32-bit executable is under `/mnt/c/Windows/SysWOW64/WindowsPowerShell/v1.0/`. After licensing, verify an offline two-CAM export against the [synthesis plan](analog-synthesis-implementation-plan.md). See the [investigation](analog-synthesis-investigation.md) for prior COM evidence and the operator export fallback.

```powershell
[Environment]::Is64BitProcess
[bool][Type]::GetTypeFromProgID('AnadigmDesigner2.Application')
```

For future automated runs, convert resolved script and job paths with `wslpath -w`, invoke native PowerShell with an argument list, and give each compiler request its own private job directory. Keep the job directory and trusted Windows launcher outside the Docker workspace. The [synthesis interface](analog-synthesis-interface.md) defines request correlation, AHF validation, and timeouts. This branch describes the full compile-to-measurement check as future work.

## Siglent instruments

The SDS804X and SDG1022X drivers both support direct LAN SCPI with TCP port 5025 by default. Use the bench-provided endpoint for each device. The USB path uses the existing `usbtmc` extra with PyVISA-py `@py`, PyUSB, and Ubuntu's libusb through `/dev/bus/usb`. This kernel has USB/IP VHCI support and reports `# CONFIG_USB_TMC is not set`. The native `/dev/usbtmc*` path is unavailable, and the existing userspace backend can operate independently of it. [Repository USBTMC setup](instrument-usbtmc.md)

The Windows session was non-elevated and `usbipd-win` was absent from PATH, the service inventory, and its standard installation path. For USB, run the install and device-specific bind from elevated Windows PowerShell. Leave bind and attach for authorized instrument bring-up. [Microsoft USB/IP instructions](https://learn.microsoft.com/en-us/windows/wsl/connect-usb)

```powershell
winget install --exact --id dorssel.usbipd-win
usbipd list
usbipd bind --busid <BUSID>
usbipd attach --wsl --busid <BUSID>
```

To check the WSL kernel and load its virtual USB/IP controller from Ubuntu:

```bash
zcat /proc/config.gz | grep -E 'CONFIG_USB_TMC|CONFIG_USBIP_VHCI_HCD'
sudo modprobe vhci-hcd
lsusb
```

Once an authorized USB attachment is in place, use `lsusb`, `pyvisa-info`, and the repository examples with `--list-usb`. Discovery sends no SCPI commands. Apply a VID/PID-specific udev rule from the USBTMC guide only if the confirmed device requires it. LAN identity queries, USB permission and binary capture qualification, and generator operation are bench tests. Review the [scope](sds804x.md) and [generator](sdg1022x.md) examples before running them since their normal operation can configure hardware.

## Raspberry Pi host connection

Ubuntu has OpenSSH and SCP. The remote controller uses a strict, noninteractive SSH session and streams a validated AHF through its own protocol. Establish a verified Pi host key and the lab's existing SSH identity or agent before trying to log in. Obtain the authorized hostname, user and remote Python path from the operator. With those details, start with the import-only SSH probe in the [remote PiKa guide](remote-pika.md). Starting `RemotePiKaController.connect()` asserts board reset. Pi-side SPI/GPIO dependencies, the remapped chip-select setup, and the worker lock are described in the [PiKa hardware guide](pika-fpaa.md) and the remote guide.

## Verification

```bash
source .venv/bin/activate
python -m pip check
python -m pytest -q tests
python -m compileall -q embedded_arena scripts
python scripts/check_configs.py
python scripts/check_docs_links.py
embedded-arena --help
embedded-arena doctor
pyvisa-info
```

Run the scripted gradient-flow benchmark in a fresh sandbox to verify the full CLI and Docker path without devices or live model calls. The first build downloads the sandbox image and its CPU dependencies.

```bash
mkdir -p "$HOME/.cache/embedded-arena"
smoke_dir=$(mktemp -d "$HOME/.cache/embedded-arena/wsl-smoke-XXXXXXXX")
EMBEDDED_ARENA_SANDBOX_PATH="$smoke_dir/sandbox" \
  CLI_LLM_SCRIPT=examples/cli_smoke_gradient_flow.jsonl \
  embedded-arena run configs/smoke/gradient-flow.yaml --llm cli/scripted \
  --iterations 1 --output-dir "$smoke_dir/output"
```

The five unit-test modules use mocked devices, transports, or remote workers. Physical checks include a real AHF upload and status reads on the PiKa, real SCPI and waveform capture on the scope, and instrument measurements involving the generator. The compiler probe can run offline after AD2 installation. For later closed-loop work, qualify that compiler export first, then qualify the approved Pi and scope path independently before running a combined benchmark. The [analog demo runbook](analog-demo-runbook.md) describes the later gates.

### Workstation results

| Component | Verified version |
| --- | --- |
| Windows build and Windows PowerShell | 10.0.26200.8457 and 5.1.26100.8457 |
| Ubuntu, WSL, and running kernel | Ubuntu 24.04.5 LTS, WSL 3.0.5.0, kernel 6.18.58.1-microsoft-standard-WSL2 |
| Git, OpenSSH, GCC | 2.43.0, 9.6p1 (Ubuntu package 3ubuntu13.20), 13.3.0 |
| Python, venv pip, Embedded Arena | 3.12.3, 26.3, 0.1.0 editable |
| Docker Engine | 29.1.3 |
| USB stack | usbutils 017, libusb 1.0.27, PyVISA 1.16.2, PyVISA-py 0.8.1, PyUSB 1.3.1 |
| Development and numeric packages | pytest 9.2.0, Ruff 0.17.6, NumPy 2.5.5 |

The editable package, provider, asset, PPK2, analog transport, and remote PiKa imports passed, as did pip dependency checks, bytecode compilation, CLI help, and documentation links. Config validation found zero errors in 23 configs and 16 warnings for optional assets and target toolchains. Doctor reported zero failures and nine warnings for unset provider keys and optional assets and toolchains.

PyVISA reported USB INSTR support via libusb. Loading the kernel's `vhci-hcd` module created two USB/IP root hubs. Passive discovery found zero instrument resources. OpenSSH strict/batch option parsing and a local SCP file copy passed. Windows PowerShell and the bidirectional file probe passed. No live Pi or instrument session was opened.

The mocked suite reported 52 passes and two failures at the untouched branch revision. The two tests in `tests/test_pika.py` expect `cfgflg_b=False` to succeed, while the driver now raises `PiKaHardwareError` for that status. Both pytest and unittest reproduced the mismatch. Resolve the expected status against an authorized bench fixture before changing driver behavior or test expectations.

The scripted gradient-flow smoke test passed in the repository's Docker sandbox with score 1.0. It exercised the scripted agent, file creation, in-container command execution, gradient check, and result logging.
