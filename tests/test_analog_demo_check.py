# File: test_analog_demo_check.py
# Purpose: Check profile, candidate, waveform and evidence handling offline.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Offline contract tests for the implemented portions of the analog demo check."""

import json
import math
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from embedded_arena import run
from embedded_arena.hardware.analog.sds804x import Waveform


def example_profile():
    """Synthetic settings for the tests, with no physical calibration implied."""
    cam = {
        "library_key": "TEST_CAM",
        "parameter": "TEST_PARAMETER",
        "units": "test units",
        "min": 0.5,
        "max": 2.0,
        "in_contact": None,
        "out_contact": "TEST_OUT",
    }
    return {
        "schema_version": 1,
        "profile_id": "synthetic-test-v1",
        "verified": True,
        "ad2": {
            "build": "TEST_BUILD",
            "chip_type": 9,
            "chip_name": "TEST_CHIP",
            "master_clock_hz": 1024,
            "clock_bindings": [],
            "osc": {**cam, "min": 64, "max": 256},
            "amp": {**cam, "in_contact": "TEST_IN"},
            "output": {"cell": "TEST_CELL", "input_contact": "TEST_IN", "wiring": "test only"},
        },
        "scope": {
            "idn_model": "SDS804X HD",
            "channel": 1,
            "coupling": "DC",
            "volts_per_div": 0.5,
            "offset_v": 0.25,
            "seconds_per_div": 0.01,
            "trigger_level_v": 0.25,
            "trigger_slope": "rising",
            "io_timeout_s": 1,
            "trigger_timeout_s": 2,
            "settle_s": 0.1,
            "max_samples": 4096,
            "min_cycles": 4,
            "min_samples_per_cycle": 16,
            "min_signal_vpp_v": 0.1,
            "safe_min_v": -1.0,
            "safe_max_v": 1.5,
            "frequency_min_hz": 64,
            "frequency_max_hz": 256,
        },
        "objective": {
            "target_frequency_hz": 128,
            "target_vpp_v": 1.0,
            "frequency_tolerance_hz": 16,
            "vpp_tolerance_v": 0.25,
            "frequency_zero_error_hz": 64,
            "vpp_zero_error_v": 1.0,
        },
    }


def example_circuit(frequency=128, gain=1.25):
    """Return a seed-shaped circuit with the supplied oscillator and gain settings."""
    return {
        "schema_version": 1,
        "modules": [
            {"id": "osc", "type": "DEMO_OSCILLATOR", "params": {"frequency_setting": frequency}},
            {"id": "amp", "type": "DEMO_AMPLIFIER", "params": {"gain_setting": gain}},
        ],
        "connections": [
            {"from": "osc.out", "to": "amp.in"},
            {"from": "amp.out", "to": "output.in"},
        ],
    }


# Construct calibration cases independently of the instrument transport.
def sine(frequency=128, vpp=1.0, count=1024):
    """Return a synthetic channel-one trace with count samples at the requested frequency in
    Hz and Vpp.
    """
    interval = 1 / 8192
    time = np.arange(count, dtype=np.float64) * interval
    voltage = 0.25 + vpp / 2 * np.sin(2 * np.pi * frequency * time)
    return Waveform(time, voltage, 1, interval, "synthetic-capture")


def load_check():
    """Return the oscillator module using the same loader as an Arena trial."""
    return run.load_check_module("analog_synthesis.py")


class CheckImportTests(TestCase):
    """Check discovery through the actual Arena module loader."""
    def test_runner_can_import_check(self):
        """Load the FPAA check through Arena's normal discovery path."""
        load_check()


class AnalogCheckTestCase(TestCase):
    """Share the loaded check while isolating each test's files and synthetic profile."""
    @classmethod
    def setUpClass(cls):
        """Cache the imported check on the test class for reuse across cases."""
        cls.check = load_check()

    def setUp(self):
        """Allocate a temporary root and a fresh profile, registering cleanup with unittest."""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.profile = example_profile()

    def write_json(self, path, value):
        """Serialize value to the fixture path so tests exercise real file decoding."""
        path.write_text(json.dumps(value), encoding="utf-8")


class EvaluateWaveformTests(AnalogCheckTestCase):
    """Exercise calibration guards and score boundaries with synthesized records."""
    def test_evaluate_score_and_inclusive_boundaries(self):
        """Check partial credit and the inclusive edges of both pass bands."""
        cases = (
            (128, 1.0, 1.0, True),
            (144, 1.25, 0.75, True),
            (112, 0.75, 0.75, True),
            (152, 1.0, 0.8125, False),
            (128, 1.5, 0.75, False),
            (152, 1.5, 0.5625, False),
            (224, 1.0, 0.5, False),
            (128, 2.25, 0.5, False),
            (224, 2.25, 0.0, False),
        )
        for frequency, vpp, score, passed in cases:
            with self.subTest(frequency=frequency, vpp=vpp):
                result = self.check.evaluate_waveform(sine(frequency, vpp), profile=self.profile)
                self.assertEqual(
                    set(result),
                    {
                        "valid",
                        "frequency_hz",
                        "vpp_v",
                        "frequency_error_hz",
                        "vpp_error_v",
                        "score",
                        "passed",
                        "reason",
                    },
                )
                self.assertTrue(result["valid"])
                self.assertIsNone(result["reason"])
                self.assertAlmostEqual(result["frequency_hz"], frequency)
                self.assertAlmostEqual(result["vpp_v"], vpp)
                self.assertAlmostEqual(result["frequency_error_hz"], abs(frequency - 128))
                self.assertAlmostEqual(result["vpp_error_v"], abs(vpp - 1.0))
                self.assertAlmostEqual(result["score"], score)
                self.assertEqual(result["passed"], passed)
                self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def assert_invalid_waveform(self, wave, profile):
        """Require the supplied wave to fail validation under profile without receiving
        credit.
        """
        result = self.check.evaluate_waveform(wave, profile=profile)
        self.assertIs(result["valid"], False)
        self.assertFalse(result["passed"])
        self.assertEqual(result["score"], 0)
        self.assertTrue(result["reason"])
        for field in ("frequency_hz", "vpp_v", "frequency_error_hz", "vpp_error_v"):
            if wave.sample_count == 0:
                self.assertIsNone(result[field])
            elif result[field] is not None:
                self.assertTrue(math.isfinite(result[field]))

    def test_evaluate_rejects_invalid_samples_and_timebase(self):
        """Reject malformed sample arrays and inconsistent time steps before scoring."""
        wave = sine()
        jitter = wave.time.copy()
        jitter[10] += wave.sample_interval / 4
        cases = {
            "empty": sine(count=0),
            "one sample": sine(count=1),
            "wrong channel": replace(wave, channel=2),
            "mismatched arrays": replace(wave, voltage=wave.voltage[:-1]),
            "two dimensions": replace(wave, voltage=wave.voltage.reshape(2, -1)),
            "NaN voltage": replace(wave, voltage=np.full_like(wave.voltage, np.nan)),
            "infinite time": replace(wave, time=np.full_like(wave.time, np.inf)),
            "nonincreasing time": replace(wave, time=wave.time[::-1]),
            "jittered time": replace(wave, time=jitter),
            "inconsistent interval": replace(wave, sample_interval=2 * wave.sample_interval),
            "over sample cap": sine(count=8192),
        }
        for name, invalid in cases.items():
            with self.subTest(case=name):
                self.assert_invalid_waveform(invalid, self.profile)

    def test_evaluate_rejects_outside_calibrated_measurement_limits(self):
        """Exclude records that cannot resolve the calibrated signal."""
        cases = (
            ("flat", sine(vpp=0.0), {}),
            ("below minimum Vpp", sine(vpp=0.05), {}),
            ("high rail", replace(sine(), voltage=sine().voltage + 1.1), {}),
            ("low rail", replace(sine(), voltage=sine().voltage - 1.6), {}),
            ("frequency outside band", sine(frequency=320), {}),
            ("too few cycles", sine(), {"min_cycles": 20}),
            ("too few samples per cycle", sine(), {"min_samples_per_cycle": 65}),
            ("coarse FFT bins", sine(count=512), {}),
        )
        for name, wave, scope_changes in cases:
            with self.subTest(case=name):
                profile = {**self.profile, "scope": {**self.profile["scope"], **scope_changes}}
                self.assert_invalid_waveform(wave, profile)


class LoadProfileTests(AnalogCheckTestCase):
    """Verify that invalid bench settings surface as setup failures."""
    def test_load_profile_accepts_complete_profile(self):
        """Load a complete profile without replacing its calibration."""
        path = self.root / "profile.json"
        self.write_json(path, self.profile)
        self.assertEqual(self.check.load_profile(path), self.profile)

    def test_load_profile_rejects_missing_file_as_setup_error(self):
        """Classify a missing profile as a bench setup failure."""
        path = self.root / "profile.json"
        with self.assertRaises(run.ExperimentSetupError):
            self.check.load_profile(path)

    def test_load_profile_rejects_malformed_json_as_setup_error(self):
        """Surface corrupt profile JSON through the setup error boundary."""
        path = self.root / "profile.json"
        path.write_text("{", encoding="utf-8")
        with self.assertRaises(run.ExperimentSetupError):
            self.check.load_profile(path)

    def test_load_profile_rejects_invalid_physical_profiles(self):
        """Reject inconsistent instrument, chip and objective settings."""
        path = self.root / "profile.json"
        cases = (
            ("unverified", (), "verified", False),
            ("wrong version", (), "schema_version", 2),
            ("empty profile id", (), "profile_id", ""),
            ("wrong chip", ("ad2",), "chip_type", 8),
            ("nonfinite clock", ("ad2",), "master_clock_hz", float("inf")),
            ("inverted CAM range", ("ad2", "osc"), "min", 512),
            ("missing native contact", ("ad2", "amp"), "in_contact", None),
            ("wrong channel", ("scope",), "channel", 2),
            ("invalid coupling", ("scope",), "coupling", "invalid"),
            ("boolean cap", ("scope",), "max_samples", True),
            ("nonpositive timeout", ("scope",), "io_timeout_s", 0),
            ("inverted voltage limits", ("scope",), "safe_min_v", 2),
            ("nonfinite target", ("objective",), "target_vpp_v", float("nan")),
            ("zero frequency tolerance", ("objective",), "frequency_tolerance_hz", 0),
            ("negative Vpp tolerance", ("objective",), "vpp_tolerance_v", -0.1),
            ("invalid tolerance order", ("objective",), "frequency_zero_error_hz", 16),
        )
        for name, sections, key, value in cases:
            with self.subTest(case=name):
                profile = example_profile()
                parent = profile
                for section in sections:
                    parent = parent[section]
                parent[key] = value
                self.write_json(path, profile)
                with self.assertRaises(run.ExperimentSetupError):
                    self.check.load_profile(path)
        for missing in ("ad2", "scope", "objective"):
            with self.subTest(missing=missing):
                profile = example_profile()
                del profile[missing]
                self.write_json(path, profile)
                with self.assertRaises(run.ExperimentSetupError):
                    self.check.load_profile(path)


class ReadCandidateTests(AnalogCheckTestCase):
    """Exercise the sandbox boundary and fixed oscillator topology."""
    def candidate_state(self):
        """Return a minimal run state and its isolated sandbox directory."""
        sandbox_dir = self.root / "sandbox"
        sandbox_dir.mkdir()
        # Use the real path resolver without constructing a Docker environment.
        sandbox = run.Sandbox.__new__(run.Sandbox)
        sandbox.sandbox_path = str(sandbox_dir)
        return run.RunState.model_construct(sandbox=sandbox), sandbox_dir

    def test_read_candidate_preserves_bytes_and_inclusive_bounds(self):
        """Keep the submitted bytes intact at the allowed parameter endpoints."""
        state, workspace = self.candidate_state()
        path = workspace / "circuit.json"
        for frequency, gain in ((128, 1.25), (64, 0.5), (256, 2.0)):
            with self.subTest(frequency=frequency, gain=gain):
                circuit = example_circuit(frequency, gain)
                source = (json.dumps(circuit, indent=2) + "\n").encode()
                path.write_bytes(source)
                raw, parsed = self.check.read_candidate(state, "circuit.json", self.profile)
                self.assertEqual(raw, source)
                self.assertEqual(parsed, circuit)
                self.assertIs(type(parsed["modules"][0]["params"]["frequency_setting"]), int)
                self.assertIs(type(parsed["modules"][1]["params"]["gain_setting"]), float)

    def test_read_candidate_rejects_invalid_parameter_values(self):
        """Exclude nonnumeric or out-of-range oscillator settings."""
        state, workspace = self.candidate_state()
        for frequency, gain in (
            (63, 1.25),
            (257, 1.25),
            (128, 0.4),
            (128, 2.1),
            (128, True),
            ("128", 1.25),
            (float("nan"), 1.25),
            (128, float("inf")),
        ):
            with self.subTest(frequency=frequency, gain=gain):
                self.write_json(workspace / "circuit.json", example_circuit(frequency, gain))
                with self.assertRaises(ValueError):
                    self.check.read_candidate(state, "circuit.json", self.profile)

    def test_read_candidate_rejects_wrong_document_shape(self):
        """Reject structural edits beyond the two tunable parameters."""
        state, workspace = self.candidate_state()
        wrong_type = example_circuit()
        wrong_type["modules"][0]["type"] = "OTHER"
        wrong_route = example_circuit()
        wrong_route["connections"][0]["to"] = "output.in"
        missing_setting = example_circuit()
        missing_setting["modules"][0]["params"].clear()
        missing_module = example_circuit()
        missing_module["modules"].pop()
        extra_module = example_circuit()
        extra_module["modules"].append({"id": "extra", "type": "OTHER", "params": {}})
        for name, circuit in (
            ("wrong schema", {**example_circuit(), "schema_version": 2}),
            ("extra field", {**example_circuit(), "save_ad2": True}),
            ("unsupported CAM type", wrong_type),
            ("changed route", wrong_route),
            ("missing module", missing_module),
            ("extra module", extra_module),
            ("missing setting", missing_setting),
            ("non-object", []),
        ):
            with self.subTest(case=name):
                self.write_json(workspace / "circuit.json", circuit)
                with self.assertRaises(ValueError):
                    self.check.read_candidate(state, "circuit.json", self.profile)

    def test_read_candidate_identifies_out_of_range_setting(self):
        """Identify the offending setting in range diagnostics."""
        state, workspace = self.candidate_state()
        self.write_json(workspace / "circuit.json", example_circuit(frequency=300))
        with self.assertRaisesRegex(ValueError, "frequency_setting"):
            self.check.read_candidate(state, "circuit.json", self.profile)

    def test_read_candidate_requires_strict_utf8_unique_keys_and_bounded_source(self):
        """Reject ambiguous, oversized and improperly encoded submissions."""
        state, workspace = self.candidate_state()
        source = json.dumps(example_circuit())
        for name, raw in (
            ("malformed JSON", b"{"),
            ("UTF-16", source.encode("utf-16")),
            (
                "duplicate key",
                source.replace(
                    '"schema_version": 1', '"schema_version": 2, "schema_version": 1'
                ).encode(),
            ),
            ("over 8 KiB", source.encode().ljust(8193)),
        ):
            with self.subTest(case=name):
                (workspace / "circuit.json").write_bytes(raw)
                with self.assertRaises(ValueError):
                    self.check.read_candidate(state, "circuit.json", self.profile)

    def test_read_candidate_requires_canonical_relative_json_path(self):
        """Require the configured sandbox filename even for otherwise valid JSON."""
        state, workspace = self.candidate_state()
        for path in (workspace / "circuit.json", workspace / "circuit.txt"):
            self.write_json(path, example_circuit())
        (workspace / "sub").mkdir()
        for path in (
            "./circuit.json",
            "sub/../circuit.json",
            "circuit.txt",
            str(workspace / "circuit.json"),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.check.read_candidate(state, path, self.profile)

    def test_read_candidate_rejects_files_outside_workspace_and_nonregular_files(self):
        """Prevent candidate reads from escaping the sandbox or using special files."""
        state, workspace = self.candidate_state()
        outside = self.root / "outside.json"
        self.write_json(outside, example_circuit())
        (workspace / "escape.json").symlink_to(outside)
        (workspace / "directory.json").mkdir()
        os.mkfifo(workspace / "pipe.json")
        for path in (
            "../outside.json",
            "escape.json",
            "directory.json",
            "pipe.json",
            "missing.json",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.check.read_candidate(state, path, self.profile)


class SaveEvidenceTests(AnalogCheckTestCase):
    """Check artifact persistence and preservation of other Arena result sections."""
    def test_save_evidence_writes_available_artifacts(self):
        """Persist the supplied source, trace and compiler evidence together."""
        iteration = self.root / "iter_0"
        raw = (json.dumps(example_circuit()) + "\n").encode()
        wave = sine()
        receipt = {"backend": "mock", "request_id": "test-request"}
        record = {"evidence": "mock", "status": "evaluated", "diagnostics": []}
        self.check.save_evidence(
            iteration, record=record, source=raw, waveform=wave, receipt=receipt
        )
        self.assertEqual((iteration / "circuit.json").read_bytes(), raw)
        self.assertEqual(json.loads((iteration / "compile-result.json").read_text()), receipt)
        with np.load(iteration / "waveform.npz", allow_pickle=False) as stored:
            self.assertEqual(set(stored.files), {"time_s", "voltage_v"})
            np.testing.assert_array_equal(stored["time_s"], wave.time)
            np.testing.assert_array_equal(stored["voltage_v"], wave.voltage)
        self.assertEqual(
            json.loads((iteration / "iter_result.json").read_text()), {"analog_demo": record}
        )

    def test_save_evidence_omits_unavailable_artifacts(self):
        """Avoid inventing artifacts for stages that never completed."""
        iteration = self.root / "iter_0"
        record = {"evidence": "none", "status": "unevaluated", "measurement": None}
        self.check.save_evidence(iteration, record=record)
        self.assertEqual({item.name for item in iteration.iterdir()}, {"iter_result.json"})
        self.assertEqual(
            json.loads((iteration / "iter_result.json").read_text()), {"analog_demo": record}
        )

    def test_save_evidence_updates_existing_record_and_preserves_other_sections(self):
        """Update analog results without erasing other checks."""
        path = self.root / "iter_result.json"
        existing = {"checks": {"prior": {"score": 0.5}}, "analog_demo": {"stage": "validate"}}
        self.write_json(path, existing)
        record = {"stage": "score", "status": "evaluated"}
        self.check.save_evidence(self.root, record=record)
        self.assertEqual(json.loads(path.read_text()), {**existing, "analog_demo": record})

    def test_save_evidence_atomically_replaces_existing_summary(self):
        """Publish a complete replacement summary in one filesystem operation."""
        path = self.root / "iter_result.json"
        previous = '{"checks": {}}'
        path.write_text(previous, encoding="utf-8")
        with path.open(encoding="utf-8") as existing_reader:
            self.check.save_evidence(self.root, record={"stage": "score"})
            self.assertEqual(existing_reader.read(), previous)

    def test_runner_appends_summary_after_save_evidence(self):
        """Keep analog evidence when Arena adds its iteration summary."""
        iteration = self.root / "trial_0" / "iter_0"
        record = {"evidence": "mock", "status": "evaluated"}
        summary = run.CheckResult(success=True, score=1.0, score_unit="normalized", feedback="test")
        config = run.Config.model_construct(
            checks=[run.load_config(run.REPO_ROOT / "configs/smoke/gradient-flow.yaml").checks[0]]
        )
        self.check.save_evidence(iteration, record=record)
        results = {config.checks[0].name: summary}
        run._write_check_summaries_to_iter_result(self.root, 0, 0, results, config)
        saved = json.loads((iteration / "iter_result.json").read_text())
        self.assertEqual(saved["analog_demo"], record)
        self.assertEqual(saved["checks"][config.checks[0].name]["score"], 1.0)

    def test_save_evidence_rejects_nonfinite_new_record_without_damaging_summary(self):
        """Preserve the last good summary if a new metric is nonfinite."""
        for existing_summary in (False, True):
            with self.subTest(existing_summary=existing_summary):
                iteration = self.root / str(existing_summary)
                path = iteration / "iter_result.json"
                previous = {"checks": {"prior": {"score": 0.5}}}
                if existing_summary:
                    iteration.mkdir()
                    self.write_json(path, previous)
                with self.assertRaises(ValueError):
                    self.check.save_evidence(
                        iteration, record={"measurement": {"score": float("nan")}}
                    )
                if existing_summary:
                    self.assertEqual(json.loads(path.read_text()), previous)
                else:
                    self.assertFalse(path.exists())

    def test_save_evidence_propagates_artifact_write_errors(self):
        """Expose artifact write failures to the caller."""
        (self.root / "circuit.json").mkdir()
        with self.assertRaises(OSError):
            self.check.save_evidence(self.root, record={"status": "unevaluated"}, source=b"{}")
        self.assertFalse((self.root / "iter_result.json").exists())
