"""Mocked PyVISA-py USBTMC discovery, messaging, and session cleanup."""

import sys
from unittest import TestCase
from unittest.mock import Mock, PropertyMock, call, patch

from embedded_arena.hardware.analog.sdg1022x import SDG1022XDriver
from embedded_arena.hardware.analog.usbtmc import SCPIError, _USBTMCConnection, discover_usbtmc

GENERATOR = "USB0::0xF4EC::0x1102::GENERATOR::INSTR"
SCOPE = "USB0::0xF4EC::0x1101::SCOPE::INSTR"


class USBTMCTests(TestCase):
    def setUp(self):
        self.manager = Mock()
        self.instrument = self.manager.open_resource.return_value
        self.pyvisa = Mock()
        self.pyvisa.ResourceManager.return_value = self.manager
        visa = patch.dict(sys.modules, {"pyvisa": self.pyvisa})
        visa.start()
        self.addCleanup(visa.stop)

    def test_discovery_filters_usb_instr_and_closes_manager(self):
        self.manager.list_resources.return_value = (SCOPE, GENERATOR, "TCPIP::name::INSTR",
                                                     "USB0::0x1::0x2::Serial::RAW")
        self.assertEqual(discover_usbtmc(), (SCOPE, GENERATOR))
        self.pyvisa.ResourceManager.assert_called_once_with("@py")
        self.manager.list_resources.assert_called_once_with("USB?*::INSTR")
        self.manager.close.assert_called_once_with()
        self.manager.open_resource.assert_not_called()

    def test_generator_identifies_and_reads_output_over_usb(self):
        self.instrument.read_raw.side_effect = [
            b"Siglent Technologies,SDG1022X,serial,firmware\r\n", b"C1:OUTP OFF,LOAD,HZ,PLRT,NOR",
        ]
        with SDG1022XDriver(usb_resource=GENERATOR, timeout=1.25) as generator:
            self.assertIn("SDG1022X", generator.identify())
            self.assertFalse(generator.output_enabled(1))
            with self.assertRaises(ValueError):
                generator.configure_waveform(1, waveform="sine", frequency_hz=1000, amplitude_vpp=2)
        self.manager.open_resource.assert_called_once_with(GENERATOR)
        self.assertEqual(self.instrument.timeout, 1250)
        self.assertIsNone(self.instrument.read_termination)
        self.assertEqual(self.instrument.write_termination, "\n")
        self.assertIs(self.instrument.send_end, True)
        self.assertEqual(
            [call.args[0] for call in self.instrument.write.call_args_list], ["*IDN?", "C1:OUTP?"]
        )
        self.instrument.close.assert_called_once_with()
        self.manager.close.assert_called_once_with()

    def test_concurrent_sessions_and_discovery_share_manager(self):
        self.manager.list_resources.return_value = (SCOPE, GENERATOR)
        first, second = Mock(), Mock()
        self.manager.open_resource.side_effect = [first, second]
        with SDG1022XDriver(usb_resource=GENERATOR) as generator:
            scope = _USBTMCConnection(SCOPE, 5)
            scope.connect()
            scope.close()
            first.read_raw.return_value = b"Siglent"
            self.assertEqual(generator.identify(), "Siglent")
            self.assertEqual(discover_usbtmc(), (SCOPE, GENERATOR))
            self.manager.close.assert_not_called()
        self.pyvisa.ResourceManager.assert_called_once_with("@py")
        first.close.assert_called_once_with()
        second.close.assert_called_once_with()
        self.manager.close.assert_called_once_with()

    def test_binary_end_of_message_handles_no_terminator_and_extra_linefeeds(self):
        self.instrument.read_raw.side_effect = [b"#13\n\x00\n", b"\r\nWAVEDESC,#13\n\x00\n\n\n"]
        connection = _USBTMCConnection(SCOPE, 5)
        connection.connect()
        self.addCleanup(connection.close)
        self.assertEqual(connection.query_block("WAV:DATA?", 3), b"\n\x00\n")
        self.assertEqual(connection.query_block("WAV:PRE?", 3), b"\n\x00\n")

    def test_rejects_bad_binary_frames(self):
        for frame, message in (
            (b"#19", "Invalid SCPI binary payload size"),
            (b"#12abx\n", "Unexpected data after"),
            (b"#0abc\n", "Invalid SCPI binary block length"),
        ):
            with self.subTest(frame=frame):
                self.instrument.read_raw.return_value = frame
                connection = _USBTMCConnection(SCOPE, 5)
                connection.connect()
                with self.assertRaisesRegex(SCPIError, message):
                    connection.query_block("WAV:DATA?", 4)
                connection.close()
        self.assertEqual(self.instrument.close.call_count, 3)
        self.assertEqual(self.manager.close.call_count, 3)

    def test_full_visa_chunk_reported_complete_is_continued(self):
        payload = b"\n\x00\r\n" * 6000
        block = b"#9000024000" + payload + b"\n\n"
        boundary = 20 * 1024
        self.instrument.read_raw.side_effect = [block[:boundary], block[boundary:]]
        connection = _USBTMCConnection(SCOPE, 5)
        connection.connect()
        self.addCleanup(connection.close)
        self.assertEqual(connection.query_block(":WAV:DATA?", len(payload)), payload)
        self.instrument.write.assert_called_once_with(":WAV:DATA?")
        self.assertEqual(self.instrument.read_raw.call_count, 2)
        self.assertGreater(self.instrument.read_raw.call_args_list[0].kwargs["size"], len(payload))

    def test_premature_completion_during_header_and_multiple_payload_chunks(self):
        self.instrument.read_raw.side_effect = [b"#", b"1", b"6a", b"\n\r", b"cd\n\r\n"]
        connection = _USBTMCConnection(SCOPE, 5)
        connection.connect()
        self.addCleanup(connection.close)
        self.assertEqual(connection.query_block(":WAV:DATA?", 6), b"a\n\rcd\n")
        self.assertEqual(self.instrument.read_raw.call_count, 5)
        self.assertEqual(self.instrument.write.call_args_list, [call(":WAV:DATA?")])

    def test_truncated_payload_reports_expected_and_received_counts(self):
        failure = TimeoutError("VISA I/O timeout")
        for continuation in (b"", failure):
            with self.subTest(continuation=continuation):
                self.instrument.read_raw.side_effect = [b"#14ab", continuation]
                connection = _USBTMCConnection(SCOPE, 5)
                connection.connect()
                with self.assertRaisesRegex(SCPIError, "expected 4 bytes .* received 2") as caught:
                    connection.query_block(":WAV:DATA?", 4)
                if continuation is failure:
                    self.assertIs(caught.exception.__cause__.__cause__, failure)
                connection.close()
        self.assertEqual(self.instrument.close.call_count, 2)
        self.assertEqual(self.manager.close.call_count, 2)

    def test_read_timeout_exposes_original_error_and_closes_session(self):
        error = TimeoutError("VISA I/O timeout")
        self.instrument.read_raw.side_effect = error
        connection = _USBTMCConnection(SCOPE, 5)
        connection.connect()
        with self.assertRaisesRegex(SCPIError, "WAV:DATA") as caught:
            connection.query_block("WAV:DATA?", 4)
        self.assertIs(caught.exception.__cause__, error)
        connection.close()
        self.instrument.close.assert_called_once_with()
        self.manager.close.assert_called_once_with()

    def test_open_failure_closes_manager(self):
        self.manager.open_resource.side_effect = OSError("Access denied")
        with self.assertRaisesRegex(SCPIError, "Access denied"):
            SDG1022XDriver(usb_resource=GENERATOR).connect()
        self.manager.close.assert_called_once_with()

    def test_missing_optional_dependencies_get_setup_message(self):
        with patch.dict(sys.modules, {"pyvisa": None}):
            with self.assertRaisesRegex(SCPIError, "usbtmc extra and libusb"):
                SDG1022XDriver(usb_resource=GENERATOR).connect()
        self.pyvisa.ResourceManager.assert_not_called()

    def test_resource_setup_failure_closes_instrument_and_manager(self):
        failure = PropertyMock(side_effect=OSError("Could not set VISA timeout"))
        with patch.object(type(self.instrument), "timeout", failure, create=True):
            with self.assertRaisesRegex(SCPIError, "VISA timeout"):
                _USBTMCConnection(SCOPE, 5).connect()
        self.instrument.close.assert_called_once_with()
        self.manager.close.assert_called_once_with()

    def test_transport_selection_requires_exactly_one_valid_target(self):
        for args in ({}, {"host": "scope.invalid", "usb_resource": SCOPE},
                     {"usb_resource": "USB0::0x1::0x2::Serial::RAW"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                SDG1022XDriver(**args)
        self.pyvisa.ResourceManager.assert_not_called()
