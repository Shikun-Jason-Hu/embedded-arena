# File: load_pika_configuration.py
# Purpose: Program a local PiKa board from an AHF supplied on the command line.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Load a primary AHF file on a Raspberry Pi with an Okika PiKa HAT."""

import argparse

from embedded_arena.hardware.analog.fpaa import PiKaDriver


def main() -> None:
    """Load the CLI-selected AHF and print pin status. Release SPI and GPIO on exit and
    propagate board errors.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ahf", nargs="?", default="../pikapy/4osc.ahf")
    parser.add_argument(
        "--chip-select-mode",
        choices=("native", "remapped"),
        default="native",
        help="use remapped when SPI0 CS0 is routed to unused BCM 7",
    )
    args = parser.parse_args()

    # Keep board ownership local to this command, including on transfer errors.
    with PiKaDriver(chip_select_mode=args.chip_select_mode) as driver:
        print(driver.load_configuration(args.ahf))
        input("Press Enter to release the PiKa GPIO and SPI resources. ")


if __name__ == "__main__":
    main()
