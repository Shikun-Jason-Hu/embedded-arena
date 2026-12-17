# File: check_sds804x.py
# Purpose: Inspect scope identity and sample data from one or more channels.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Capture a known bench signal on one or more SDS804X HD channels."""

import argparse

from embedded_arena.hardware.analog.sds804x import SDS804XDriver
from embedded_arena.hardware.analog.usbtmc import discover_usbtmc


def main() -> None:
    """Parse CLI options and list USB resources or configure channels and print one triggered
    capture. The context releases the scope on acquisition errors.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", nargs="?", help="oscilloscope IP address")
    parser.add_argument("--usb", metavar="RESOURCE", help="USB VISA INSTR resource name")
    parser.add_argument("--list-usb", action="store_true", help="list USBTMC resources and exit")
    parser.add_argument("--timeout", type=float, default=5.0, help="I/O timeout in seconds")
    parser.add_argument("--channels", type=int, nargs="+", choices=(1, 2, 3, 4), default=[1])
    parser.add_argument("--volts-per-div", type=float, default=0.1)
    parser.add_argument("--seconds-per-div", type=float, default=0.001)
    parser.add_argument("--trigger-level", type=float, default=0.0)
    args = parser.parse_args()

    if sum((args.host is not None, args.usb is not None, args.list_usb)) != 1:
        parser.error("supply exactly one of host, --usb RESOURCE, or --list-usb")
    # Enumerate resources without arming the scope.
    if args.list_usb:
        resources = discover_usbtmc()
        print("\n".join(resources) or "No USBTMC instruments found.")
        return

    with SDS804XDriver(args.host, usb_resource=args.usb, timeout=args.timeout) as scope:
        print(scope.identify())
        for channel in args.channels:
            scope.configure_channel(
                channel, enabled=True, coupling="DC", volts_per_div=args.volts_per_div,
            )
        scope.set_timebase(args.seconds_per_div)
        # Use the first requested input as the common trigger for all records.
        scope.configure_edge_trigger(args.channels[0], level=args.trigger_level)
        for channel, record in scope.read_waveforms(args.channels).items():
            print(
                f"CH{channel} acquisition {record.acquisition_id}, "
                f"{record.sample_count} samples at {record.sample_interval:g} s"
            )
            print(f"First sample: {record.time[0]:g} s, {record.voltage[0]:g} V")


if __name__ == "__main__":
    main()
