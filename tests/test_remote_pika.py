# File: test_remote_pika.py
# Purpose: Check the SSH protocol with local workers and simulated Pi hardware.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Exercise the PiKa SSH protocol with a local worker and mocked hardware."""

import base64
import fcntl
import io
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from embedded_arena.hardware.analog.fpaa import AHFError, PiKaStatus
from embedded_arena.hardware.analog.fpaa.remote import (
    RemotePiKaController,
    RemotePiKaError,
    RemotePiKaTimeout,
    _serve,
)

AHF = b"00\r\n00\r\n00\r\n00\r\n00\r\nD5\r\nB7\r\n20\r\n01\r\n00\r\n01\r\nc1\r\n80"
STATUS = PiKaStatus(True, True, True)
# Run the worker protocol over local pipes with a substituted board driver.
WORKER = """
import sys
from pathlib import Path
from unittest.mock import patch
from embedded_arena.hardware.analog.fpaa import PiKaHardwareError, PiKaStatus
from embedded_arena.hardware.analog.fpaa.remote import _serve

def load(path):
    contents = path.read_bytes()
    if contents != bytes.fromhex(sys.argv[2]):
        raise AssertionError("AHF source bytes changed")
    if sys.argv[3] == "error":
        raise PiKaHardwareError("ERR_B low")
    return PiKaStatus(True, True, True)

with patch("embedded_arena.hardware.analog.fpaa.remote.PiKaDriver") as factory:
    driver = factory.return_value.__enter__.return_value
    driver.load_configuration.side_effect = load
    driver.get_status.return_value = PiKaStatus(True, True, True)
    _serve(sys.stdin.buffer, sys.stdout.buffer, Path(sys.argv[1]))
"""


class RemotePiKaTests(TestCase):
    """Exercise the host controller against local workers that share a temporary board lock."""
    def setUp(self):
        """Isolate the AHF and advisory lock paths for each worker session."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.lock_path = Path(directory.name) / "board.lock"
        self.path = Path(directory.name) / "approved.ahf"
        self.path.write_bytes(AHF)
        self.popen = subprocess.Popen

    def launch(self, script, *args):
        """Start script with the supplied arguments and return a subprocess registered for
        cleanup.
        """
        process = self.popen(
            [sys.executable, "-c", script, *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
        )
        self.addCleanup(self.reap, process)
        return process

    def worker(self, mode="ok"):
        """Return a local protocol worker configured for the selected response mode."""
        return self.launch(WORKER, str(self.lock_path), AHF.hex(), mode)

    @staticmethod
    def reap(process):
        """Terminate a lingering worker and release its subprocess resources."""
        if process.poll() is None:
            process.kill()
        process.stdin.close()
        process.stdout.close()
        process.wait()

    def test_program_and_poll_in_one_ssh_session(self):
        """Reuse the same worker for programming and status polling."""
        process = self.worker()
        with patch(
            "embedded_arena.hardware.analog.fpaa.remote.subprocess.Popen", return_value=process
        ) as ssh:
            with RemotePiKaController("pika", remote_python="/opt/pika python/bin/python") as pi:
                pi.connect()
                self.assertEqual(pi.load_configuration(self.path), STATUS)
                self.assertEqual(pi.get_status(), STATUS)
                with self.lock_path.open("a") as lock:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            pi.close()
        ssh.assert_called_once()
        command = ssh.call_args.args[0]
        self.assertIn("BatchMode=yes", command)
        self.assertIn("StrictHostKeyChecking=yes", command)
        self.assertEqual(command[-2], "pika")
        self.assertIn("'/opt/pika python/bin/python' -m", command[-1])
        self.assertEqual(process.returncode, 0)
        with self.lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_reports_busy_before_opening_hardware(self):
        """Reject a competing board lease before opening Pi peripherals."""
        with self.lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            process = self.worker()
            with patch(
                "embedded_arena.hardware.analog.fpaa.remote.subprocess.Popen", return_value=process
            ):
                with self.assertRaises(RemotePiKaError) as error:
                    RemotePiKaController("pika").connect()
            self.assertEqual(error.exception.code, "busy")

    def test_remote_hardware_error_preserves_session_for_status(self):
        """Allow status inspection after a remote board error."""
        process = self.worker("error")
        with patch(
            "embedded_arena.hardware.analog.fpaa.remote.subprocess.Popen", return_value=process
        ), RemotePiKaController("pika") as pi:
            with self.assertRaisesRegex(RemotePiKaError, "ERR_B low") as error:
                pi.load_configuration(self.path)
            self.assertEqual(error.exception.code, "hardware")
            self.assertEqual(pi.get_status(), STATUS)

    def test_invalid_local_file_is_rejected(self):
        """Reject invalid local configuration before transfer."""
        self.path.write_bytes(b"invalid")
        with self.assertRaises(AHFError):
            RemotePiKaController("pika").load_configuration(self.path)

    def test_connection_failure_and_operation_timeout(self):
        """Distinguish SSH startup failure from a stalled operation."""
        with patch(
            "embedded_arena.hardware.analog.fpaa.remote.subprocess.Popen",
            side_effect=FileNotFoundError("ssh"),
        ):
            with self.assertRaisesRegex(RemotePiKaError, "Could not start SSH"):
                RemotePiKaController("pika").connect()

        process = self.launch(
            "import time; print('{\"ok\":true}', flush=True); input(); time.sleep(30)"
        )
        with patch(
            "embedded_arena.hardware.analog.fpaa.remote.subprocess.Popen", return_value=process
        ), RemotePiKaController("pika", timeout=0.5) as pi:
            with self.assertRaisesRegex(RemotePiKaTimeout, "status timed out"):
                pi.get_status()
        self.assertIsNotNone(process.returncode)

    def test_unexpected_disconnect_is_reported(self):
        """Report EOF from a worker that exits mid-session."""
        process = self.launch("print('{\"ok\":true}', flush=True); input()")
        with patch(
            "embedded_arena.hardware.analog.fpaa.remote.subprocess.Popen", return_value=process
        ), RemotePiKaController("pika") as pi:
            with self.assertRaisesRegex(RemotePiKaError, "SSH ended before replying"):
                pi.get_status()

    def test_worker_uses_remapped_driver_and_closes_on_eof(self):
        """Check remapped chip select and board release when input ends."""
        factory = MagicMock()
        driver = factory.return_value.__enter__.return_value
        wire = {"operation": "load", "ahf": base64.b64encode(AHF).decode("ascii")}
        source = io.BytesIO(json.dumps(wire).encode() + b"\n")
        output = io.BytesIO()

        def load(path):
            """Capture the staged configuration at path and return simulated active pin
            levels.
            """
            self.assertEqual(path.read_bytes(), AHF)
            return STATUS

        driver.load_configuration.side_effect = load
        with patch("embedded_arena.hardware.analog.fpaa.remote.PiKaDriver", factory):
            _serve(source, output, self.lock_path)
        factory.assert_called_once_with(chip_select_mode="remapped")
        factory.return_value.__exit__.assert_called_once_with(None, None, None)
        self.assertEqual(len(output.getvalue().splitlines()), 2)
        self.assertFalse(driver.load_configuration.call_args.args[0].exists())

    def test_worker_rejects_bad_base64_without_calling_hardware_load(self):
        """Reject invalid Base64 before passing bytes to the board driver."""
        source = io.BytesIO(b'{"operation":"load","ahf":"!"}\n')
        output = io.BytesIO()
        with patch("embedded_arena.hardware.analog.fpaa.remote.PiKaDriver") as factory:
            _serve(source, output, self.lock_path)
        factory.return_value.__enter__.return_value.load_configuration.assert_not_called()
        error = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual(error["code"], "configuration")
