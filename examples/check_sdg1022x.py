# File: check_sdg1022x.py
# Purpose: Exercise generator discovery and controlled output on a bench.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Verify SDG1022X settings and optionally emit a low-amplitude bench signal."""

import argparse

from embedded_arena.hardware.analog.sdg1022x import SDG1022XDriver
from embedded_arena.hardware.analog.usbtmc import discover_usbtmc


def main() -> None:
    """List USB resources or configure a 1 kHz sine on the selected channel. Only the enable
    flag requests live output. Close the generator on exit.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", nargs="?", help="function generator IP address")
    parser.add_argument("--usb", metavar="RESOURCE", help="USB VISA INSTR resource name")
    parser.add_argument("--list-usb", action="store_true", help="list USBTMC resources and exit")
    parser.add_argument("--timeout", type=float, default=5.0, help="I/O timeout in seconds")
    parser.add_argument("--channel", type=int, choices=(1, 2), default=1)
    parser.add_argument("--enable", action="store_true", help="enable until Enter or interruption")
    args = parser.parse_args()

    if sum((args.host is not None, args.usb is not None, args.list_usb)) != 1:
        parser.error("supply exactly one of host, --usb RESOURCE, or --list-usb")
    # Discovery returns before any channel configuration.
    if args.list_usb:
        resources = discover_usbtmc()
        print("\n".join(resources) or "No USBTMC instruments found.")
        return

    with SDG1022XDriver(args.host, usb_resource=args.usb, timeout=args.timeout) as generator:
        print(generator.identify())
        settings = generator.configure_waveform(
            args.channel, waveform="sine", frequency_hz=1000, amplitude_vpp=0.2,
        )
        print(settings)
        # Require explicit CLI opt-in before driving the connected circuit.
        if args.enable:
            generator.enable_output(args.channel)
            input("Output enabled. Press Enter to turn it off. ")
            generator.disable_output(args.channel)
        print(f"CH{args.channel} output enabled: {generator.output_enabled(args.channel)}")


if __name__ == "__main__":
    main()
