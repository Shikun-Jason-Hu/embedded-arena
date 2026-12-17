# File: test_sdg1022x.py
# Purpose: Check generator output interlocks and readback with scripted replies.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Mocked SDG1022X command, limits, readback, and cleanup tests."""

import io
from unittest import TestCase
from unittest.mock import Mock

from embedded_arena.hardware.analog.sdg1022x import SCPIError, SDG1022XDriver

OFF = b"C1:OUTP OFF,LOAD,HZ,PLRT,NOR\n"
ON = b"C1:OUTP ON,LOAD,HZ,PLRT,NOR\n"
SETTINGS = (
    b"C1:BSWV WVTP,SINE,FRQ,1000HZ,PERI,0.001S,AMP,0.2V,"
    b"OFST,-0.1V,HLEV,0V,LLEV,-0.2V,PHSE,30\n"
)
REQUEST = dict(waveform="sine", frequency_hz=1000, amplitude_vpp=0.2, offset_v=-0.1, phase_deg=30)


class SDG1022XTests(TestCase):
    """Verify generator command ordering and shutdown with scripted SCPI responses."""
    def make_driver(self, replies=b""):
        """Return a driver backed by the supplied sequence of simulated socket replies."""
        self.reader = io.BytesIO(replies)
        self.socket = Mock()
        self.socket.makefile.return_value = self.reader
        self.factory = Mock(return_value=self.socket)
        return SDG1022XDriver("generator.invalid", socket_factory=self.factory)

    # Inspect transmitted commands separately from the simulated instrument replies.
    def commands(self):
        """Return the captured SCPI commands in transmission order."""
        return [args[0].decode().strip() for args, _ in self.socket.sendall.call_args_list]

    def test_identify_configure_enable_and_disable_on_close(self):
        """Verify output shutdown after a successful generator session."""
        driver = self.make_driver(
            b"Siglent Technologies,SDG1022X,serial,firmware\n"
            + OFF + OFF + SETTINGS + OFF + SETTINGS + ON + OFF
        )
        with driver:
            self.assertIn("SDG1022X", driver.identify())
            result = driver.configure_waveform(1, **REQUEST)
            self.assertEqual(
                (result.waveform, result.frequency_hz, result.amplitude_vpp,
                 result.offset_v, result.phase_deg),
                ("SINE", 1000, 0.2, -0.1, 30),
            )
            driver.enable_output(1)
        self.assertEqual(self.commands(), [
            "*IDN?", "C1:OUTP OFF", "C1:OUTP?", "C1:MDWV STATE,OFF", "C1:SWWV STATE,OFF",
            "C1:BTWV STATE,OFF", "C1:CMBN OFF", "C1:HARM HARMSTATE,OFF", "C1:OUTP LOAD,HZ",
            "C1:OUTP PLRT,NOR", "C1:BSWV WVTP,SINE", "C1:BSWV FRQ,1000", "C1:BSWV AMP,0.2",
            "C1:BSWV OFST,-0.1", "C1:BSWV PHSE,30", "C1:OUTP?", "C1:BSWV?", "C1:OUTP?",
            "C1:BSWV?", "C1:OUTP ON", "C1:OUTP?", "C1:OUTP OFF", "C1:OUTP?",
        ])
        self.factory.assert_called_once_with(("generator.invalid", 5025), 5.0)
        self.socket.close.assert_called_once()
        self.assertTrue(self.reader.closed)

    def test_invalid_settings_are_rejected_before_commands(self):
        """Block invalid waveform requests before any instrument traffic."""
        with self.make_driver() as driver:
            for changes in (
                {"waveform": "arb"}, {"frequency_hz": float("nan")}, {"frequency_hz": 100_001},
                {"amplitude_vpp": 0}, {"amplitude_vpp": 2}, {"offset_v": 0.95}, {"phase_deg": 361},
            ):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    driver.configure_waveform(1, **(REQUEST | changes))
            with self.assertRaises(ValueError):
                driver.configure_waveform(3, **REQUEST)
        self.assertEqual(self.commands(), [])

    def test_refuses_enable_without_configuration(self):
        """Require a verified waveform before enabling output."""
        with self.make_driver() as driver, self.assertRaisesRegex(SCPIError, "Configure C1"):
            driver.enable_output(1)
        self.assertEqual(self.commands(), [])

    def test_rejects_out_of_limit_readback_without_enabling(self):
        """Block output when measured settings exceed the allowed envelope."""
        with self.make_driver(OFF + OFF + SETTINGS.replace(b"AMP,0.2V", b"AMP,2V")) as driver:
            with self.assertRaisesRegex(SCPIError, "out-of-limit"):
                driver.configure_waveform(1, **REQUEST)
            with self.assertRaisesRegex(SCPIError, "Configure C1"):
                driver.enable_output(1)
        self.assertNotIn("C1:OUTP ON", self.commands())

    def test_refuses_enable_if_load_has_changed(self):
        """Recheck the load before sending the enable command."""
        with self.make_driver(OFF + OFF + SETTINGS + OFF.replace(b"HZ", b"50")) as driver:
            driver.configure_waveform(1, **REQUEST)
            with self.assertRaisesRegex(SCPIError, "Hi-Z"):
                driver.enable_output(1)
        self.assertNotIn("C1:OUTP ON", self.commands())

    def test_explicit_disable_and_status_on_second_channel(self):
        """Verify independent status and shutdown for channel two."""
        replies = (ON + OFF + OFF).replace(b"C1:", b"C2:")
        with self.make_driver(replies) as driver:
            self.assertTrue(driver.output_enabled(2))
            driver.disable_output(2)
            self.assertFalse(driver.output_enabled(2))
        self.assertEqual(self.commands(), ["C2:OUTP?", "C2:OUTP OFF", "C2:OUTP?", "C2:OUTP?"])

    def test_enable_failure_attempts_shutdown(self):
        """Attempt shutdown if enabling leaves output state uncertain."""
        with self.make_driver(OFF + OFF + SETTINGS + OFF + SETTINGS + OFF + OFF) as driver:
            driver.configure_waveform(1, **REQUEST)
            with self.assertRaisesRegex(SCPIError, "did not confirm"):
                driver.enable_output(1)
        self.assertEqual(
            self.commands()[-4:], ["C1:OUTP ON", "C1:OUTP?", "C1:OUTP OFF", "C1:OUTP?"]
        )

    def test_unconfirmed_shutdown_reports_error_and_releases_socket(self):
        """Release the socket while surfacing unconfirmed output shutdown."""
        driver = self.make_driver(OFF + OFF + SETTINGS + OFF + SETTINGS + ON + ON)
        with self.assertRaisesRegex(SCPIError, "Could not confirm output off"):
            with driver:
                driver.configure_waveform(1, **REQUEST)
                driver.enable_output(1)
        self.socket.close.assert_called_once()
        self.assertTrue(self.reader.closed)

    def test_failed_socket_connection_preserves_cause(self):
        """Preserve the underlying connection error for diagnosis."""
        driver = self.make_driver()
        failure = OSError("connection failed")
        self.factory.side_effect = failure
        with self.assertRaises(SCPIError) as error:
            driver.connect()
        self.assertIs(error.exception.__cause__, failure)
