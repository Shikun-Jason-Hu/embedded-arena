"""Load a primary AHF file on a Raspberry Pi with an Okika PiKa HAT."""

import argparse

from embedded_arena.hardware.analog.fpaa import PiKaDriver


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ahf", nargs="?", default="../pikapy/4osc.ahf")
    parser.add_argument(
        "--chip-select-mode",
        choices=("native", "remapped"),
        default="native",
        help="use remapped when SPI0 CS0 is routed to unused BCM 7",
    )
    args = parser.parse_args()

    with PiKaDriver(chip_select_mode=args.chip_select_mode) as driver:
        print(driver.load_configuration(args.ahf))
        input("Press Enter to release the PiKa GPIO and SPI resources. ")


if __name__ == "__main__":
    main()
