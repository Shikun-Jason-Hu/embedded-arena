# File: test_pika.py
# Purpose: Check PiKa sequencing and cleanup with substituted hardware interfaces.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Mocked tests for the PiKa programming path."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, PropertyMock, call, patch

from embedded_arena.hardware.analog.fpaa import (
    AHFError,
    PiKaConnectionError,
    PiKaDriver,
    PiKaHardwareError,
    PiKaStatus,
    read_ahf,
)

PAYLOAD = bytes.fromhex("00 00 00 00 00 D5 B7 20 01 00 01 C1 80 01 00 2A")


class PiKaTests(TestCase):
    """Check pin sequencing and failure cleanup using simulated GPIO and SPI."""
    def setUp(self):
        """Prepare mock board interfaces and a temporary configuration fixture."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "circuit.ahf"
        self.path.write_bytes(b"\r\n".join(f"{byte:02x}".encode() for byte in PAYLOAD))

        self.spi = Mock()
        self.spi.xfer2.side_effect = lambda data: [0] * len(data)
        self.gpio = Mock(BCM=11, IN=1, OUT=0, LOW=0, HIGH=1)
        self.gpio.input.side_effect = {23: 0, 24: 1, 25: 1}.__getitem__
        self.sleep = Mock()
        self.driver = PiKaDriver(spi_factory=lambda: self.spi, gpio=self.gpio, sleep=self.sleep)

    def test_load_preserves_payload_and_sequences_hardware(self):
        """Check exact SPI bytes and the order of reset and status operations."""
        # Combine both interfaces on one timeline to verify reset delays and SPI ordering.
        events = Mock()
        events.attach_mock(self.spi, "spi")
        events.attach_mock(self.gpio, "gpio")
        events.attach_mock(self.sleep, "sleep")
        with self.driver as driver:
            self.assertIs(driver, self.driver)
            driver.connect()
            self.assertEqual(read_ahf(self.path), PAYLOAD)
            self.assertEqual(driver.load_configuration(self.path), PiKaStatus(False, True, True))
        self.spi.open.assert_called_once_with(0, 0)
        self.assertEqual(
            (self.spi.mode, self.spi.no_cs, self.spi.lsbfirst,
             self.spi.bits_per_word, self.spi.max_speed_hz),
            (0, True, False, 8, 32_000_000),
        )
        self.gpio.setmode.assert_called_once_with(self.gpio.BCM)
        self.assertEqual(self.spi.xfer2.call_args_list, [call([0]), call(list(PAYLOAD))])
        events.assert_has_calls([
            call.gpio.output(26, 0),
            call.gpio.output(14, 1),
            call.gpio.output(5, 0),
            call.gpio.output(6, 0),
            call.gpio.output(8, 0),
            call.sleep(0.02),
            call.gpio.output(26, 1),
            call.sleep(0.1),
            call.spi.xfer2([0]),
            call.gpio.input(23),
            call.gpio.input(24),
            call.gpio.input(25),
            call.spi.xfer2(list(PAYLOAD)),
            call.gpio.input(23),
            call.gpio.input(24),
            call.gpio.input(25),
        ])
        self.spi.close.assert_called_once_with()
        self.gpio.cleanup.assert_called_once_with(
            [26, 23, 24, 25, 8, 14, 5, 6, 16, 17, 18, 19, 20, 21, 12, 13]
        )

    def test_invalid_files_leave_hardware_untouched(self):
        """Reject bad AHF input before changing board state."""
        valid = self.path.read_bytes()
        with self.driver:
            for content in (
                b"", b"00\n", b"01\n" + valid[4:], valid + b"\nGG", valid + b"\n100",
                valid + b"\n\n", valid + b"\n\xff", valid[:46],
                valid + b"\n00" * 4096,
            ):
                with self.subTest(length=len(content), tail=content[-8:]):
                    self.path.write_bytes(content)
                    with self.assertRaises(AHFError):
                        self.driver.load_configuration(self.path)
            self.path.unlink()
            with self.assertRaises(AHFError):
                self.driver.load_configuration(self.path)
            self.gpio.output.assert_not_called()
            self.spi.xfer2.assert_not_called()

    def test_remapped_chip_select_keeps_spi_default_and_controls_bcm8(self):
        """Verify manual BCM8 control with remapped chip select."""
        driver = PiKaDriver(
            chip_select_mode="remapped",
            spi_factory=lambda: self.spi,
            gpio=self.gpio,
            sleep=self.sleep,
        )
        with patch.object(
            type(self.spi), "no_cs", new_callable=PropertyMock, create=True
        ) as no_cs:
            with driver:
                self.assertEqual(driver.load_configuration(self.path), PiKaStatus(False, True, True))
            no_cs.assert_not_called()
        self.spi.open.assert_called_once_with(0, 0)
        self.gpio.setup.assert_any_call(8, self.gpio.OUT, initial=self.gpio.LOW)
        self.gpio.output.assert_any_call(8, self.gpio.LOW)
        self.assertEqual(self.spi.xfer2.call_args_list, [call([0]), call(list(PAYLOAD))])

    def test_native_no_cs_failure_is_reported_and_cleaned_up(self):
        """Unwind initialization when native SPI chip select cannot be disabled."""
        failure = OSError(22, "Invalid argument")
        with patch.object(
            type(self.spi), "no_cs", new_callable=PropertyMock, create=True, side_effect=failure
        ) as no_cs:
            with self.assertRaises(PiKaConnectionError) as error:
                self.driver.connect()
            no_cs.assert_called_once_with(True)
        self.assertIs(error.exception.__cause__, failure)
        self.spi.xfer2.assert_not_called()
        self.spi.close.assert_called_once_with()
        self.gpio.cleanup.assert_called_once()

    def test_disconnected_operations_and_reconnect(self):
        """Reject disconnected access and permit a fresh connection."""
        for operation in (self.driver.get_status, self.driver.reset):
            with self.assertRaises(PiKaConnectionError):
                operation()
        self.driver.close()
        with self.driver:
            self.assertEqual(self.driver.get_status(), PiKaStatus(False, True, True))
        with self.driver:
            self.assertEqual(self.driver.get_status(), PiKaStatus(False, True, True))
        self.driver.close()
        self.assertEqual(self.spi.close.call_count, 2)

    def test_missing_platform_dependency(self):
        """Report missing Pi libraries at the hardware boundary."""
        with patch(
            "embedded_arena.hardware.analog.fpaa.transport.importlib.import_module",
            side_effect=ModuleNotFoundError("RPi.GPIO"),
        ):
            with self.assertRaises(PiKaConnectionError):
                PiKaDriver().connect()

    def test_open_failure_releases_both_interfaces(self):
        """Release both interfaces when connection setup fails."""
        self.spi.open.side_effect = OSError("SPI unavailable")
        with self.assertRaises(PiKaConnectionError) as error:
            with self.driver:
                self.fail("context should not open")
        self.assertIsInstance(error.exception.__cause__, OSError)
        self.driver.close()
        self.spi.close.assert_called_once_with()
        self.gpio.cleanup.assert_called_once()

    def test_partial_gpio_setup_failure(self):
        """Clean up already claimed pins after a partial GPIO failure."""
        self.gpio.setup.side_effect = [None, RuntimeError("GPIO unavailable")]
        with self.assertRaises(PiKaConnectionError):
            self.driver.connect()
        self.gpio.cleanup.assert_called_once_with([26, 23])
        self.spi.open.assert_not_called()

    def test_spi_failure_and_short_transfer(self):
        """Treat a short SPI transfer as a failed configuration."""
        for response in (OSError("transfer failed"), []):
            with self.subTest(response=response):
                self.spi.xfer2.side_effect = [[0], response]
                with self.assertRaises(PiKaHardwareError) as error, self.driver:
                    self.driver.load_configuration(self.path)
                self.assertIsInstance(error.exception.__cause__, OSError)
        self.assertEqual(self.spi.close.call_count, 2)
        self.assertEqual(self.gpio.cleanup.call_count, 2)

    def test_board_error_before_and_after_payload(self):
        """Detect error pin transitions on either side of the SPI write."""
        for status, expected_transfers in (([0, 0, 0], 1), ([0, 0, 1, 0, 0, 0], 2)):
            with self.subTest(expected_transfers=expected_transfers):
                self.gpio.input.side_effect = status
                self.spi.xfer2.reset_mock()
                with self.assertRaisesRegex(PiKaHardwareError, "ERR_B"), self.driver:
                    self.driver.load_configuration(self.path)
                self.assertEqual(self.spi.xfer2.call_count, expected_transfers)

    def test_gpio_read_and_reset_failures(self):
        """Propagate GPIO failures during reset and status reads."""
        with self.driver:
            self.gpio.input.side_effect = OSError("GPIO read failed")
            with self.assertRaisesRegex(PiKaHardwareError, "status pins"):
                self.driver.get_status()
            self.gpio.output.side_effect = OSError("GPIO write failed")
            with self.assertRaisesRegex(PiKaHardwareError, "reset failed"):
                self.driver.reset()
            self.spi.xfer2.assert_not_called()

    def test_cleanup_releases_gpio_even_if_spi_close_fails(self):
        """Release pins even when the SPI device fails to close."""
        self.spi.close.side_effect = OSError("close failed")
        with self.assertRaisesRegex(PiKaHardwareError, "close PiKa SPI"), self.driver:
            pass
        self.gpio.cleanup.assert_called_once_with(
            [26, 23, 24, 25, 8, 14, 5, 6, 16, 17, 18, 19, 20, 21, 12, 13]
        )

    def test_cleanup_preserves_context_error(self):
        """Keep the original context exception visible after cleanup faults."""
        self.gpio.cleanup.side_effect = OSError("cleanup failed")
        with self.assertLogs("embedded_arena.hardware.analog.fpaa.transport", level="ERROR"):
            with self.assertRaisesRegex(ValueError, "body failed"), self.driver:
                raise ValueError("body failed")
        self.spi.close.assert_called_once_with()
