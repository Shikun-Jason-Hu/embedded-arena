# File: ad2_wrapper.py
# Purpose: Drive interactive AD2 sessions through local COM or the PowerShell bridge.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# 12/9/26
# Author: Aaron Wong
"""Stateful Python wrapper around AnadigmDesigner2.Application COM automation.

Supports two execution modes transparently:
  1. Native Windows (`sys.platform == "win32"`): Drives the COM server directly
     in-process via `pywin32` (`pythoncom` + `win32com.client`).
  2. WSL / Linux: Spawns a persistent Windows PowerShell JSON-RPC bridge
     (`ad2_session_server.ps1`) over STDIN/STDOUT pipes so Linux callers can
     build, wire, inspect, and export AN231E04 FPAA designs without leaving WSL.
"""

from __future__ import annotations

import json
import select
import subprocess
import sys
from pathlib import Path
from typing import Any

# Default WSL-accessible paths to Windows PowerShell and the persistent COM server script.
DEFAULT_POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
DEFAULT_SERVER_SCRIPT = "/mnt/c/ad2_worker/ad2_session_server.ps1"


class AD2ComError(RuntimeError):
    """Raised when an AnadigmDesigner2 COM call, RPC transport, or parameter check fails."""


def _iter_com_collection(collection: Any):
    """Iterate 1-based or 0-based COM collections safely in pywin32.

    AnadigmDesigner2 exposes several COM collections that either fail standard
    Python `IDispatch` iteration or use 1-based `.Item(idx)` indexing. This
    generator tries standard iteration first and falls back to indexed lookup.
    """
    try:
        for item in collection:
            yield item
        return
    except Exception:
        pass

    count = int(collection.Count)
    for idx in range(1, count + 1):
        try:
            yield collection.Item(idx)
        except Exception:
            yield collection(idx)


def _get_com_by_name(collection: Any, name: str) -> Any:
    """Look up a named object inside an AD2 COM collection or raise AD2ComError."""
    for item in _iter_com_collection(collection):
        if str(item.Name) == name:
            return item
    raise AD2ComError(f"COM item '{name}' not found.")


class AD2ComWrapper:
    """High-level stateful wrapper over AnadigmDesigner2.Application COM automation.

    Provides context-manager lifecycle management (`with AD2ComWrapper() as ad2:`),
    chip/CAM instantiation, parameter coercion checks, clock configuration,
    contact wiring, introspection, and single- or multi-chip AHF export.
    """

    # AD2 device family code for the Anadigm AN231E04 dynamically reconfigurable FPAA.
    AN231E04_CHIP_CODE = 9

    def __init__(
        self,
        *,
        powershell_bin: str = DEFAULT_POWERSHELL,
        server_script: str = DEFAULT_SERVER_SCRIPT,
        rpc_timeout: float = 15.0,
    ) -> None:
        """Initialize wrapper configuration and empty COM/subprocess session handles.

        Args:
            powershell_bin: Path to `powershell.exe` when running under WSL.
            server_script: Path to `ad2_session_server.ps1` on local Windows NTFS.
            rpc_timeout: Maximum seconds to wait for each JSON-RPC response from AD2.
        """
        # Select one owner for the design, either local COM or the persistent bridge.
        self._is_windows = sys.platform == "win32"
        self._powershell_bin = powershell_bin
        self._server_script = server_script
        self._rpc_timeout = rpc_timeout
        self._proc: subprocess.Popen[str] | None = None  # PowerShell child in bridge mode.

        # Native Windows pywin32 COM state (unused when bridging through PowerShell).
        self._pythoncom: Any = None
        self._app: Any = None
        self._doc: Any = None
        self._workspace: Any = None
        self._chip: Any = None
        self._cams: dict[str, Any] = {}

    def __enter__(self) -> "AD2ComWrapper":
        """Enter context manager by establishing the AD2 COM session."""
        self.Connect()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        """Exit context manager and guarantee clean AD2 shutdown."""
        self.Close()

    def Connect(self) -> None:
        """Instantiate AnadigmDesigner2.Application directly or via the WSL RPC bridge."""
        if self._is_windows:
            import pythoncom
            import win32com.client

            # Initialize the COM apartment on the calling thread and dispatch AD2.
            self._pythoncom = pythoncom
            self._pythoncom.CoInitialize()
            self._app = win32com.client.Dispatch("AnadigmDesigner2.Application")
            return

        # Under WSL, verify both powershell.exe and the local NTFS server script exist.
        if not Path(self._powershell_bin).is_file():
            raise AD2ComError(f"Windows powershell.exe not found at {self._powershell_bin}")
        server_path = Path(self._server_script)
        if not server_path.is_file():
            raise AD2ComError(f"PowerShell COM server script not found at {server_path}")

        # Launch the persistent PowerShell COM server with line-buffered UTF-8 pipes.
        win_script = self._to_windows_path(server_path)
        self._proc = subprocess.Popen(
            [
                self._powershell_bin,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                win_script,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._rpc("Connect")

    def Create_design(self) -> None:
        """Open a new blank AnadigmDesigner2 schematic document and workspace."""
        if self._is_windows:
            self._doc = self._app.Document
            self._doc.OpenNew()
            self._workspace = self._app.Workspace
            return
        self._rpc("Create_design")

    def Create_chip(self, chip_type: int = AN231E04_CHIP_CODE) -> None:
        """Add the target FPAA chip (default `9` = AN231E04) to the active workspace."""
        if self._is_windows:
            self._chip = self._workspace.Chips.Add(int(chip_type))
            return
        self._rpc("Create_chip", chip_type=int(chip_type))

    def Add_cam(self, cam_name: str, alias: str | None = None) -> str:
        """Instantiate a CAM module (`library\\\\name`) on the chip and return its lookup key.

        Args:
            cam_name: Fully qualified AD2 library CAM identifier (e.g. `Oscillator\\OscillatorSine`).
            alias: Optional short handle (e.g. `"osc"`) used in subsequent parameter/wiring calls.
        """
        key = alias or cam_name
        if self._is_windows:
            cam_obj = self._chip.Cams.Add(cam_name)
            self._cams[key] = cam_obj
            return key
        return str(self._rpc("Add_cam", cam_name=cam_name, alias=alias))

    def Set_parameter(
        self,
        cam: str,
        param_name: str,
        value: float,
        *,
        tolerance: float | None = 1e-6,
    ) -> float:
        """Set a numeric CAM parameter and verify AD2 did not silently coerce it.

        AD2 frequently snaps out-of-range or unachievable clock-ratio values to the
        nearest realizable value. Return the actual value of param_name on cam.
        Raise AD2ComError if the absolute difference exceeds tolerance.
        Passing None accepts the reported value without a comparison.
        """
        target = float(value)
        if self._is_windows:
            param_obj = _get_com_by_name(self._cams[cam].Parameters, param_name)
            param_obj.Value = target
            actual = float(param_obj.Value)
        else:
            actual = float(self._rpc("Set_parameter", cam=cam, param=param_name, value=target))

        if tolerance is not None and abs(actual - target) > tolerance:
            raise AD2ComError(
                f"AD2 coerced '{cam}.{param_name}' from {target} to {actual} (tol={tolerance})"
            )
        return actual

    def Set_clock(
        self,
        clock_name: str,
        value: Any = None,
        *,
        frequency: float | None = None,
        divider: int | None = None,
    ) -> dict[str, Any]:
        """Configure a chip clock domain by frequency, divider, or property dict."""
        if self._is_windows:
            clk = _get_com_by_name(self._chip.Clocks, clock_name)
            if frequency is not None:
                clk.Frequency = float(frequency)
            if divider is not None:
                clk.Divider = int(divider)
            if value is not None:
                if isinstance(value, dict):
                    for k, v in value.items():
                        setattr(clk, k, v)
                else:
                    clk.Frequency = float(value)
            return {"name": str(clk.Name), "frequency": clk.Frequency, "divider": clk.Divider}

        res = self._rpc(
            "Set_clock",
            clock_name=clock_name,
            value=value,
            frequency=frequency,
            divider=divider,
        )
        return dict(res) if isinstance(res, dict) else {"value": res}

    def Connect_wire(
        self,
        src_cam: str,
        src_contact: str,
        dst_cam: str,
        dst_contact: str,
    ) -> bool:
        """Connect an output contact on `src_cam` to an input contact on `dst_cam`."""
        if self._is_windows:
            c1 = _get_com_by_name(self._cams[src_cam].Contacts, src_contact)
            c2 = _get_com_by_name(self._cams[dst_cam].Contacts, dst_contact)
            c1.ConnectWire(c2)
            return bool(c1.IsConnected)
        return bool(
            self._rpc(
                "Connect_wire",
                src_cam=src_cam,
                src_contact=src_contact,
                dst_cam=dst_cam,
                dst_contact=dst_contact,
            )
        )

    def Export_ahf(self, output_path: str | Path, daisy_chain_chips: int = 4) -> Path:
        """Export the AN231E04 AHF bitstream (default 4-chip PiKa HAT daisy chain).

        When `daisy_chain_chips > 1`, Chip 1's configuration frame is combined with
        passthrough frames from `daisy_chain_chips - 1` auxiliary chips (retaining
        Chip 1's 4-byte header, stripping intermediate `"00"` terminators, and
        appending a single `"00"` end-of-stream marker) so all 4 devices on the
        PiKa board shift and assert `ACTIVATE` together.
        """
        chain_len = int(daisy_chain_chips)
        if chain_len < 1:
            raise ValueError("daisy_chain_chips must be >= 1")
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)

        if self._is_windows:
            win_out = str(out.resolve())
            if out.exists():
                out.unlink()
            if chain_len == 1:
                # Single-chip export directly from the primary chip.
                self._chip.WriteConfigData(win_out, 0)
            else:
                # Export Chip 1, append passthrough payloads for chips 2..N, and terminate with "00".
                c1_tmp = out.with_suffix(".tmp1.ahf")
                self._chip.WriteConfigData(str(c1_tmp.resolve()), 0)
                c1_lines = c1_tmp.read_text(encoding="ascii").splitlines()
                c1_tmp.unlink(missing_ok=True)
                chained = list(c1_lines[:-1])
                for dev_idx in range(2, chain_len + 1):
                    aux = self._workspace.Chips.Add(int(self._chip.ChipType))
                    aux_tmp = out.with_suffix(f".tmp{dev_idx}.ahf")
                    aux.WriteConfigData(str(aux_tmp.resolve()), 0)
                    aux_lines = aux_tmp.read_text(encoding="ascii").splitlines()
                    aux_tmp.unlink(missing_ok=True)
                    chained.extend(aux_lines[4:-1])
                chained.append("00")
                out.write_bytes(("\r\n".join(chained) + "\r\n").encode("ascii"))
            if not out.is_file() or out.stat().st_size == 0:
                raise AD2ComError(f"WriteConfigData produced no output at {out}")
            return out

        # Delegate AHF generation and daisy-chain assembly to the PowerShell server.
        win_out = self._to_windows_path(out)
        self._rpc("Export_ahf", output_path=win_out, daisy_chain_chips=chain_len)
        if not out.is_file() or out.stat().st_size == 0:
            raise AD2ComError(f"WriteConfigData produced no output at {out}")
        return out

    def Close(self) -> None:
        """Release COM references and shut down AnadigmDesigner2 without save prompts."""
        if self._is_windows:
            try:
                # Drop child references without calling Workspace.Clear() (which can trigger save dialogs).
                self._cams.clear()
                self._chip = None
                self._workspace = None
                self._doc = None
                if self._app is not None:
                    try:
                        # Quit(2) passes adDoNotSaveChanges so AD2 exits immediately without modal prompts.
                        self._app.Quit(2)
                    except Exception:
                        self._app.Quit()
                    self._app = None
            finally:
                if self._pythoncom is not None:
                    self._pythoncom.CoUninitialize()
            return

        # In WSL bridge mode, instruct the PowerShell server to close AD2 and exit, then reap pipes.
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._rpc("Close")
            except Exception:
                pass
            finally:
                for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                try:
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=2)
                self._proc = None

    def List_available_cams(self) -> list[str]:
        """Return all installed CAM library identifiers in `library\\\\name` format."""
        if self._is_windows:
            out: list[str] = []
            for lib in _iter_com_collection(self._app.CamLibraries):
                lib_name = str(lib.Name)
                for ct in _iter_com_collection(lib.CamTypes):
                    cam_name = ct if isinstance(ct, str) else str(ct.Name)
                    out.append(f"{lib_name}\\\\{cam_name}")
            return out
        result = self._rpc("List_available_cams")
        return list(result) if isinstance(result, list) else ([str(result)] if result else [])

    def List_cams(self) -> list[str]:
        """Return the names of all CAMs currently placed on the active chip."""
        if self._is_windows:
            return [str(cam.Name) for cam in _iter_com_collection(self._chip.Cams)]
        result = self._rpc("List_cams")
        return list(result) if isinstance(result, list) else ([str(result)] if result else [])

    def Get_parameters(self, cam: str) -> list[dict[str, Any]]:
        """Return all parameter names and current values for a placed CAM."""
        if self._is_windows:
            return [
                {"name": str(p.Name), "value": p.Value}
                for p in _iter_com_collection(self._cams[cam].Parameters)
            ]
        result = self._rpc("Get_parameters", cam=cam)
        if isinstance(result, dict):
            return [result]
        return list(result) if isinstance(result, list) else []

    def Get_contacts(self, cam: str) -> list[str]:
        """Return all contact pin names exposed by a placed CAM."""
        if self._is_windows:
            return [str(c.Name) for c in _iter_com_collection(self._cams[cam].Contacts)]
        result = self._rpc("Get_contacts", cam=cam)
        return list(result) if isinstance(result, list) else ([str(result)] if result else [])

    def Get_clocks(self) -> list[dict[str, Any]]:
        """Return all chip clock names, frequencies, and dividers."""
        if self._is_windows:
            return [
                {"name": str(clk.Name), "frequency": clk.Frequency, "divider": clk.Divider}
                for clk in _iter_com_collection(self._chip.Clocks)
            ]
        result = self._rpc("Get_clocks")
        if isinstance(result, dict):
            return [result]
        return list(result) if isinstance(result, list) else []

    # Snake_case and PascalCase method aliases for caller convenience.
    # Expose Python-style names without maintaining a second set of COM methods.
    connect = Connect
    create_design = Create_design
    create_chip = Create_chip
    add_cam = Add_cam
    set_parameter = Set_parameter
    set_clock = Set_clock
    connect_wire = Connect_wire
    export_ahf = Export_ahf
    ExportAHF = Export_ahf
    close = Close
    list_available_cams = List_available_cams
    list_cams = List_cams
    get_parameters = Get_parameters
    get_contacts = Get_contacts
    get_clocks = Get_clocks

    def _rpc(self, op: str, **kwargs: Any) -> Any:
        """Send one JSON-RPC request line to `ad2_session_server.ps1` and parse its reply.

        Uses `select.select` with `self._rpc_timeout` so a blocked Windows COM
        dialog raises a clear `AD2ComError` and kills the worker instead of hanging.
        """
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise AD2ComError("Not connected; call Connect() first.")
        payload = json.dumps({"op": op, **kwargs})
        self._proc.stdin.write(payload + "\n")
        self._proc.stdin.flush()

        # Wait up to rpc_timeout seconds for a line on STDOUT before aborting.
        ready, _, _ = select.select([self._proc.stdout], [], [], self._rpc_timeout)
        if not ready:
            self._proc.kill()
            err = self._proc.stderr.read() if self._proc.stderr else ""
            raise AD2ComError(
                f"AD2 timed out after {self._rpc_timeout}s during {op} "
                f"(check Windows desktop for an open dialog): {err.strip()}"
            )

        raw = self._proc.stdout.readline()
        if not raw:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            raise AD2ComError(f"PowerShell COM session ended unexpectedly: {err.strip()}")
        data = json.loads(raw)
        if not data.get("ok"):
            raise AD2ComError(f"AD2 COM error in {op}: {data.get('error')}")
        return data.get("result")

    @staticmethod
    def _to_windows_path(wsl_path: Path) -> str:
        """Convert a WSL path (e.g. `/mnt/c/...`) into a native Windows path (`C:\\...`)."""
        res = subprocess.run(
            ["wslpath", "-w", str(wsl_path.resolve())],
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip()