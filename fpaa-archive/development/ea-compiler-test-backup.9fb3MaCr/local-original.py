import hashlib
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from embedded_arena.hardware.analog.compiler import (
    CompileFailure,
    compile_circuit,
    make_request,
    verify_export,
    windows_path,
)

# Parser fixture only. These bytes were never compiled by AD2.
AHF = b"00\r\n00\r\n00\r\n00\r\n00\r\nD5\r\nB7\r\n20\r\n01\r\n00\r\n01\r\n02\r\n03\r\n"
BUILD = "ILLUSTRATIVE_BUILD"
FIXTURES = Path(__file__).resolve().parents[1] / "data/analog"


@pytest.fixture
def request_data():
    circuit = json.loads((FIXTURES / "oscillator-demo-buggy.json").read_text())
    return make_request(circuit, profile_id="osc-demo-illustrative-v1")


def write_result(job, request, *, ahf=AHF, status="ok", **changes):
    result = {
        "schema_version": 1,
        **{key: request[key] for key in ("request_id", "circuit_sha256", "profile_id")},
        "backend": "ad2-com",
        "build": BUILD,
        "status": status,
        "diagnostics": [],
        **changes,
    }
    if status == "ok":
        (job / "design.ahf").write_bytes(ahf)
        result["artifact"] = {
            "format": "an231e04-primary-ahf",
            "filename": "design.ahf",
            "byte_count": len(ahf),
            "sha256": hashlib.sha256(ahf).hexdigest(),
        }
    (job / "result.json").write_text(json.dumps(result))
    return result


def test_request_snapshot_and_digest(request_data):
    circuit = request_data["circuit"]
    retry = make_request(circuit, profile_id=request_data["profile_id"])
    assert retry["request_id"] != request_data["request_id"]
    assert retry["circuit_sha256"] == request_data["circuit_sha256"]
    reference = json.loads((FIXTURES / "oscillator-demo-reference.json").read_text())
    assert (
        make_request(reference, profile_id=retry["profile_id"])["circuit_sha256"]
        != retry["circuit_sha256"]
    )
    circuit["modules"][0]["params"]["frequency_setting"] = float("nan")
    assert retry["circuit"]["modules"][0]["params"]["frequency_setting"] == 80
    with pytest.raises(ValueError):
        make_request(circuit, profile_id=retry["profile_id"])


def test_windows_path_passes_spaces_as_one_argument(tmp_path):
    path = tmp_path / "job with spaces"
    path.mkdir()
    with patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, stdout="C:\\job with spaces\r\n"),
    ) as run:
        assert windows_path(path) == "C:\\job with spaces"
        assert run.call_args.args[0] == ["wslpath", "-w", str(path)]
        run.return_value.stdout = "\\\\wsl.localhost\\Ubuntu"
        with pytest.raises(CompileFailure, match="Windows drive"):
            windows_path(path)
        run.side_effect = subprocess.TimeoutExpired("wslpath", 5)
        with pytest.raises(CompileFailure, match="Windows drive"):
            windows_path(path)
    with pytest.raises(CompileFailure):
        windows_path(path / "missing")


@pytest.mark.parametrize(
    "field,value",
    [
        ("backend", "mock"),
        ("request_id", "stale"),
        ("circuit_sha256", "different"),
        ("build", "unknown"),
        ("profile_id", "wrong"),
    ],
)
def test_rejects_mismatched_receipt(tmp_path, request_data, field, value):
    write_result(tmp_path, request_data, **{field: value})
    with pytest.raises(CompileFailure) as error:
        verify_export(tmp_path, request_data, expected_build=BUILD)
    assert error.value.receipt is None


@pytest.mark.parametrize(
    "mode", ["missing", "changed", "symlink", "invalid", "spi_limit", "ascii_limit"]
)
def test_rejects_invalid_artifacts(tmp_path, request_data, mode):
    data = {
        "invalid": b"00\n",
        "spi_limit": AHF + b"01\n" * 4096,
        "ascii_limit": AHF + b"01\r\n" * 4096,
    }.get(mode, AHF)
    write_result(tmp_path, request_data, ahf=data)
    design = tmp_path / "design.ahf"
    if mode == "changed":
        design.write_bytes(b"00\r\n" + AHF[4:-4] + b"04\r\n")
    if mode in ("missing", "symlink"):
        design.unlink()
    if mode == "symlink":
        other = tmp_path / "outside.ahf"
        other.write_bytes(AHF)
        design.symlink_to(other)
    with pytest.raises(CompileFailure) as error:
        verify_export(tmp_path, request_data, expected_build=BUILD)
    assert error.value.code == "invalid_export"


@pytest.mark.parametrize(
    "outcome", ["ok", "rejected", "error", "timeout", "nonzero", "bad_receipt"]
)
def test_compile_lifecycle(tmp_path, monkeypatch, request_data, outcome):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    script = tmp_path / "compiler with spaces.ps1"
    script.touch()
    marker = tmp_path / "state/embedded-arena/analog-demo/recovery-required.json"
    destination = tmp_path / "design.ahf"

    def native_process(args, **kwargs):
        assert args[1:4] == ["-NoProfile", "-NonInteractive", "-File"]
        assert args[4] == "C:\\compiler with spaces.ps1"
        assert kwargs["shell"] is False
        assert marker.exists()
        job = kwargs["cwd"]
        assert json.loads((job / "request.json").read_text()) == request_data
        assert (job / "profile.json").read_bytes() == profile.read_bytes()
        if outcome == "timeout":
            (job / "process.json").write_text(
                json.dumps(
                    {
                        "pid": 42,
                        "start_time_utc": "test time",
                        "request_id": request_data["request_id"],
                    }
                )
            )
            raise subprocess.TimeoutExpired(args, 60)
        if outcome == "nonzero":
            return subprocess.CompletedProcess(args, 1)
        if outcome != "bad_receipt":
            write_result(
                job,
                request_data,
                status=outcome,
                diagnostics=[
                    {
                        "code": "candidate_invalid",
                        "message": "Invalid route",
                        "path": "/connections/0",
                    }
                ]
                if outcome == "rejected"
                else [],
            )
        return subprocess.CompletedProcess(args, 0)

    profile = FIXTURES / "oscillator-demo-profile.json"
    options = {
        "job_root": tmp_path,
        "script": script,
        "profile_path": profile,
        "powershell": script,
        "expected_build": BUILD,
        "destination": destination,
    }
    module = "embedded_arena.hardware.analog.compiler"
    with (
        patch(module + ".windows_path", side_effect=lambda path: "C:\\" + path.name),
        patch("subprocess.run", side_effect=native_process) as run,
    ):
        if outcome == "ok":
            compiled = compile_circuit(request_data, **options)
            assert compiled.path.read_bytes() == AHF
            assert compiled.receipt["request_id"] == request_data["request_id"]
        else:
            with pytest.raises(CompileFailure) as error:
                compile_circuit(request_data, **options)
            assert error.value.candidate_error is (outcome == "rejected")
            if outcome == "rejected":
                assert str(error.value) == "Invalid route"
            assert not destination.exists()
        assert marker.exists() is (outcome in ("timeout", "nonzero", "bad_receipt"))
        if outcome == "timeout":
            assert json.loads(marker.read_text())["pid"] == 42
        if marker.exists():
            with pytest.raises(CompileFailure) as error:
                compile_circuit(request_data, **options)
            assert error.value.code == "recovery_required"
        assert run.call_count == 1
