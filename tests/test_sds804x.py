# File: test_sds804x.py
# Purpose: Check Siglent triggering, transfer limits and waveform conversion offline.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Mocked SDS804X HD SCPI and waveform tests."""

import io
import struct
import sys
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from embedded_arena.hardware.analog.sds804x import AcquisitionTimeout, SCPIError, SDS804XDriver


def block(payload: bytes, prefix: bytes = b"") -> bytes:
    """Frame payload as a definite-length SCPI block following an optional prefix."""
    return prefix + f"#9{len(payload):09d}".encode() + payload + b"\n\n"


def descriptor(channel: int, *, count: int = 4, bits: int = 12, delay: float = 2e-6) -> bytes:
    """Build a WAVEDESC fixture with the requested channel, count, ADC width and delay in
    seconds.
    """
    data = bytearray(346)
    data[:8] = b"WAVEDESC"
    struct.pack_into("<i", data, 116, count)
    struct.pack_into("<fff", data, 156, 0.5, 0.125, 256)
    struct.pack_into("<h", data, 172, bits)
    struct.pack_into("<fd", data, 176, 2.5e-7, delay)
    struct.pack_into("<h", data, 324, 11)  # 1 us/div
    struct.pack_into("<f", data, 328, 10)
    struct.pack_into("<h", data, 344, channel - 1)
    return bytes(data)


class FragmentedResponse(io.RawIOBase):
    """Simulate TCP reads that split headers and samples across fragments."""

    def __init__(self, data: bytes) -> None:
        """Retain data as the unread portion of the simulated response."""
        self.remaining = io.BytesIO(data)

    def readable(self) -> bool:
        """Advertise read support to the buffered stream wrapper."""
        return True

    def readinto(self, target) -> int:
        """Copy a fragment into target and return its length, or zero at EOF."""
        # Force the reader to cross transport boundaries inside descriptor fields.
        fragment = self.remaining.read(min(3, len(target)))
        target[:len(fragment)] = fragment
        return len(fragment)


class SDS804XTests(TestCase):
    """Check trigger state and calibrated waveform decoding with simulated instrument
    replies.
    """
    def make_driver(self, responses: bytes) -> SDS804XDriver:
        """Return a driver backed by the supplied sequence of simulated socket replies."""
        self.reader = io.BufferedReader(FragmentedResponse(responses))
        self.socket = Mock()
        self.socket.makefile.return_value = self.reader
        self.factory = Mock(return_value=self.socket)
        return SDS804XDriver("scope.invalid", socket_factory=self.factory)

    def commands(self) -> list[str]:
        """Return the captured SCPI commands in transmission order."""
        return [args[0].decode().rstrip("\n") for args, _ in self.socket.sendall.call_args_list]

    def test_single_waveform_decodes_little_endian_signed_words_and_scales(self):
        # -256, 0, 256 and 2570. The last sample embeds two LF bytes.
        """Convert signed little-endian samples to calibrated volts and seconds."""
        samples = b"\x00\xff\x00\x00\x00\x01\x0a\x0a"
        driver = self.make_driver(
            b"ON\r\nStop\n" + block(descriptor(1), b"WAVEDESC,")
            + b"1000\n" + block(samples) + b"Stop\n"
        )
        with driver:
            wave = driver.read_waveform(1)
        self.assertEqual(wave.time.dtype, np.float64)
        self.assertEqual(wave.voltage.dtype, np.float64)
        self.assertEqual(wave.time.shape, (4,))
        self.assertEqual(wave.voltage.shape, (4,))
        np.testing.assert_allclose(wave.time, [-3e-6, -2.75e-6, -2.5e-6, -2.25e-6])
        np.testing.assert_allclose(wave.voltage, [-6.25, -1.25, 3.75, 48.9453125])
        self.assertAlmostEqual(wave.sample_interval, 2.5e-7)
        self.assertEqual(wave.channel, 1)
        self.assertEqual(wave.sample_count, 4)
        self.assertTrue(wave.acquisition_id)
        self.assertIn(":WAV:BYT LSB", self.commands())
        self.assertIn(":WAV:WIDT WORD", self.commands())
        self.factory.assert_called_once_with(("scope.invalid", 5025), 5.0)
        self.socket.close.assert_called_once()
        self.assertTrue(self.reader.closed)

    @patch("embedded_arena.hardware.analog.sds804x.time.sleep")
    def test_multi_channel_reads_one_stopped_acquisition_and_multiple_blocks(self, sleep):
        """Read multiple channels in chunks without rearming between channels."""
        driver = self.make_driver(
            b"ON\nON\nReady\nTrig'd\nStop\n"
            + block(descriptor(1, count=3)) + b"2\n"
            + block(struct.pack("<hh", 32, -32)) + block(struct.pack("<h", 256))
            + block(descriptor(2, count=3, bits=8)) + b"3\n"
            + block(b"\x80\x00\x7f") + b"Stop\n"
        )
        with driver:
            waves = driver.read_waveforms([1, 2])
        self.assertEqual(list(waves), [1, 2])
        self.assertEqual(waves[1].acquisition_id, waves[2].acquisition_id)
        self.assertEqual(waves[2].channel, 2)
        np.testing.assert_array_equal(waves[1].time, waves[2].time)
        np.testing.assert_allclose(waves[1].voltage, [-0.625, -1.875, 3.75])
        np.testing.assert_allclose(waves[2].voltage, [-3.75, -1.25, 1.23046875])
        commands = self.commands()
        self.assertEqual(commands.count(":TRIG:MODE SING"), 1)
        self.assertEqual(commands.count(":WAV:DATA?"), 3)
        self.assertEqual(commands[commands.index(":TRIG:MODE SING") + 1:][:4],
                         [":TRIG:STAT?", ":TRIG:STAT?", ":TRIG:STAT?", ":WAV:BYT LSB"])
        self.assertIn(":WAV:STAR 2", commands)
        self.assertIn(":WAV:POIN 1", commands)
        self.assertIn(":WAV:WIDT BYTE", commands)
        self.assertEqual(commands[-1], ":TRIG:STAT?")
        self.assertEqual(sleep.call_count, 2)

    def test_preserves_individual_origins_and_assigns_new_id_for_next_capture(self):
        """Keep per-channel timing while assigning a fresh ID to the next trigger."""
        driver = self.make_driver(
            b"ON\nON\nStop\n"
            + block(descriptor(1, count=1)) + b"1000\n" + block(b"\0\0")
            + block(descriptor(2, count=1, delay=3e-6)) + b"1000\n" + block(b"\0\0")
            + b"Stop\nON\nStop\n"
            + block(descriptor(1, count=1)) + b"1000\n" + block(b"\0\0")
            + b"Stop\n"
        )
        with driver:
            waves = driver.read_waveforms([1, 2])
            following = driver.read_waveform(1)
        self.assertAlmostEqual(waves[1].time[0], -3e-6)
        self.assertAlmostEqual(waves[2].time[0], -2e-6)
        self.assertNotEqual(waves[1].acquisition_id, following.acquisition_id)

    def test_usb_reads_two_channels_from_the_same_stopped_acquisition(self):
        """Associate USB channel records with the same stopped acquisition."""
        visa = Mock()
        manager = visa.ResourceManager.return_value
        instrument = manager.open_resource.return_value
        instrument.read_raw.side_effect = [
            b"ON\r\n", b"ON", b"Stop\n",
            block(descriptor(1, count=2)), b"2",
            block(b"\x00\xff"),
            block(b"\x0a\x0a")[:-2],
            block(descriptor(2, count=2)), b"2\n",
            block(b"\x00\x00"), block(b"\x00\x01"), b"Stop",
        ]
        with (
            patch.dict(sys.modules, {"pyvisa": visa}),
            patch("embedded_arena.hardware.analog.usbtmc._USBTMCConnection.preferred_block_bytes", 2),
        ):
            with SDS804XDriver(usb_resource="USB0::0xF4EC::0x1101::SCOPE::INSTR") as scope:
                waves = scope.read_waveforms([1, 2])
        self.assertEqual(waves[1].acquisition_id, waves[2].acquisition_id)
        np.testing.assert_array_equal(waves[1].time, waves[2].time)
        np.testing.assert_allclose(waves[1].voltage, [-6.25, 48.9453125])
        np.testing.assert_allclose(waves[2].voltage, [-1.25, 3.75])
        commands = [call.args[0] for call in instrument.write.call_args_list]
        self.assertEqual(commands.count(":TRIG:MODE SING"), 1)
        self.assertEqual(commands.count(":WAV:DATA?"), 4)
        self.assertEqual(commands.count(":WAV:POIN 1"), 4)
        self.assertEqual(commands[-1], ":TRIG:STAT?")
        instrument.close.assert_called_once_with()
        manager.close.assert_called_once_with()

    @patch("embedded_arena.hardware.analog.sds804x.time.monotonic", side_effect=[0, 11])
    def test_trigger_timeout_disarms_acquisition(self, _monotonic):
        """Stop a pending trigger when the deadline expires."""
        driver = self.make_driver(b"ON\nReady\n")
        with driver, self.assertRaises(AcquisitionTimeout):
            driver.read_waveform(1)
        self.assertEqual(self.commands()[-1], ":TRIG:STOP")

    def test_rejects_wrong_channel_and_does_not_fetch_data(self):
        """Reject mismatched channel metadata before fetching ADC data."""
        driver = self.make_driver(b"ON\nStop\n" + block(descriptor(2)))
        with driver, self.assertRaisesRegex(SCPIError, "identify channel 1"):
            driver.read_waveform(1)
        self.assertNotIn(":WAV:DATA?", self.commands())

    def test_accepts_capture_at_sample_limit_and_forwards_limit(self):
        """Accept a record exactly at the caller's sample budget."""
        samples = struct.pack("<hhhh", -256, 0, 256, 512)
        driver = self.make_driver(
            b"ON\nStop\n" + block(descriptor(1, count=4))
            + b"1000\n" + block(samples) + b"Stop\n"
        )
        with (
            driver,
            patch.object(driver, "read_waveforms", wraps=driver.read_waveforms) as read_many,
            patch.object(driver, "_fetch_waveform", wraps=driver._fetch_waveform) as fetch,
        ):
            wave = driver.read_waveform(1, trigger_timeout=2.0, max_samples=4)
        read_many.assert_called_once_with((1,), trigger_timeout=2.0, max_samples=4)
        fetch.assert_called_once_with(1, wave.acquisition_id, max_samples=4)
        self.assertEqual(wave.sample_count, 4)
        np.testing.assert_allclose(wave.voltage, [-6.25, -1.25, 3.75, 8.75])
        self.assertEqual(self.commands().count(":WAV:DATA?"), 1)

    def test_rejects_oversize_capture_before_data_request_or_allocation(self):
        """Reject excessive counts before allocating storage or requesting data."""
        driver = self.make_driver(b"ON\nStop\n" + block(descriptor(1, count=5)))
        with (
            driver,
            patch("embedded_arena.hardware.analog.sds804x.np.empty") as allocate_voltage,
            patch("embedded_arena.hardware.analog.sds804x.np.arange") as allocate_time,
            self.assertRaisesRegex(SCPIError, r"5 samples.*limit of 4"),
        ):
            driver.read_waveforms([1], max_samples=4)
        self.assertIn(":WAV:PRE?", self.commands())
        self.assertNotIn(":WAV:DATA?", self.commands())
        allocate_voltage.assert_not_called()
        allocate_time.assert_not_called()

    def test_rejects_invalid_sample_limits_before_communication(self):
        """Validate the sample budget before touching the instrument."""
        driver = self.make_driver(b"")
        with driver:
            for read, channels in ((driver.read_waveform, 1), (driver.read_waveforms, [1])):
                for limit in (0, -1, 1.0, 1.5, True, False, "4"):
                    with self.subTest(method=read.__name__, limit=limit):
                        with self.assertRaisesRegex(ValueError, "max_samples"):
                            read(channels, max_samples=limit)
                        self.socket.sendall.assert_not_called()

    def test_omitted_and_none_sample_limits_preserve_waveform_readout(self):
        """Preserve unrestricted reads when the optional budget is absent."""
        samples = struct.pack("<hhhhh", -256, 0, 256, 512, 768)
        for method, channels in (("read_waveform", 1), ("read_waveforms", [1])):
            for options in ({}, {"max_samples": None}):
                with self.subTest(method=method, options=options):
                    driver = self.make_driver(
                        b"ON\nStop\n" + block(descriptor(1, count=5))
                        + b"1000\n" + block(samples) + b"Stop\n"
                    )
                    with driver:
                        result = getattr(driver, method)(channels, **options)
                    wave = result if method == "read_waveform" else result[1]
                    self.assertEqual(wave.sample_count, 5)
                    np.testing.assert_allclose(wave.voltage, [-6.25, -1.25, 3.75, 8.75, 13.75])
                    self.assertEqual(self.commands().count(":WAV:DATA?"), 1)

    def test_truncated_binary_response_closes_connection(self):
        """Discard a stream ending inside a binary payload."""
        driver = self.make_driver(
            b"ON\nStop\n" + block(descriptor(1)) + b"1000\n#18\x00\xff"
        )
        with driver, self.assertRaisesRegex(SCPIError, "Unexpected end"):
            driver.read_waveform(1)
        self.socket.close.assert_called_once()

    def test_disabled_channel_does_not_arm_capture(self):
        """Refuse to trigger on a disabled channel."""
        driver = self.make_driver(b"ON\nOFF\n")
        with driver, self.assertRaisesRegex(SCPIError, "Enable channel 2"):
            driver.read_waveforms([1, 2])
        self.assertEqual(self.commands(), [":CHAN1:SWIT?", ":CHAN2:SWIT?"])

    def test_socket_failure_releases_resources_and_preserves_cause(self):
        """Clean up a failed TCP session while retaining the original cause."""
        driver = self.make_driver(b"")
        failure = TimeoutError("send timed out")
        self.socket.sendall.side_effect = failure
        with driver, self.assertRaises(SCPIError) as error:
            driver.identify()
        self.assertIs(error.exception.__cause__, failure)
        self.socket.close.assert_called_once()
        self.assertTrue(self.reader.closed)

    def test_scope_resuming_during_readout_rejects_capture(self):
        """Discard a record if the scope resumes during download."""
        driver = self.make_driver(
            b"ON\nStop\n" + block(descriptor(1, count=1))
            + b"1000\n" + block(b"\0\0") + b"Ready\n"
        )
        with driver, self.assertRaisesRegex(SCPIError, "resumed"):
            driver.read_waveform(1)

    def test_identification_channel_timebase_trigger_and_measurement(self):
        """Check the SCPI sequence from identification through scalar readout."""
        driver = self.make_driver(b"Siglent Technologies,SDS804X HD,serial,firmware\n2.4E+03\n")
        with driver:
            self.assertIn("SDS804X HD", driver.identify())
            driver.configure_channel(2, enabled=True, coupling="dc", volts_per_div=0.5, offset=-1)
            driver.set_timebase(0.001)
            driver.configure_edge_trigger(2, level=0, slope="falling")
            self.assertEqual(driver.measure(2, "freq"), 2400)
        self.assertEqual(self.commands(), [
            "*IDN?", ":CHAN2:COUP DC", ":CHAN2:SCAL 0.5", ":CHAN2:OFFS -1", ":CHAN2:SWIT ON",
            ":TIM:SCAL 0.001", ":TRIG:TYPE EDGE", ":TRIG:EDGE:SOUR C2", ":TRIG:EDGE:SLOP FALL",
            ":TRIG:EDGE:LEV 0", ":MEAS:SIMP:SOUR C2", ":MEAS:SIMP:ITEM FREQ,ON",
            ":MEAS:SIMP:VAL? FREQ",
        ])
