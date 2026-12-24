"""Command line: python -m sipi board.kicad_pcb"""

import argparse
import sys
from pathlib import Path

from .altium import open_board
from .kicad import BoardError
from .power import PowerFileError, check_power, read_setup, template
from .report import html_report, text_report
from .signal import Limits, check_signals


def _target(text):
    pattern, _, ohms = text.rpartition("=")
    try:
        value = float(ohms)
    except ValueError:
        value = 0
    if not pattern or not 0 < value < 1000:
        raise argparse.ArgumentTypeError(f"{text!r} is not like 'USB*=90'")
    return pattern, value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="sipi", description="Check the fast signals and the power rails on a circuit board.")
    parser.add_argument("board", type=Path, help="a KiCad .kicad_pcb file or an Altium .PcbDoc file")
    parser.add_argument("--html", type=Path, metavar="FILE", help="also write a web page report")
    parser.add_argument("--tolerance", type=float, default=Limits.tolerance, metavar="PERCENT",
                        help="allowed impedance error (default %(default)g)")
    parser.add_argument("--impedance", type=_target, action="append", default=[], metavar="SIGNAL=OHMS",
                        help="target for a signal or net, with * as a wildcard; may be repeated")
    parser.add_argument("--max-skew", type=float, default=Limits.skew, metavar="PS",
                        help="allowed mismatch within a pair, in picoseconds (default %(default)g)")
    parser.add_argument("--max-plane-gap", type=float, default=Limits.plane_gap, metavar="MM",
                        help="allowed track length without a plane (default %(default)g)")
    parser.add_argument("--no-typical-targets", action="store_true",
                        help="do not assume a target from names such as USB or HDMI")
    parser.add_argument("--ignore-board-rules", action="store_true",
                        help="use --max-skew even where an Altium board has its own length rule")
    parser.add_argument("--power", type=Path, metavar="FILE",
                        help="power file (default: the board's name with .power.json, if it exists)")
    parser.add_argument("--power-template", type=Path, metavar="FILE",
                        help="write a power file to fill in, then stop")
    parser.add_argument("--kicad-cli", metavar="FILE",
                        help="KiCad's kicad-cli program, which converts Altium boards (default: look for it)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")  # Windows would use its own encoding for files and pipes
    limits = Limits(args.tolerance, args.max_skew, args.max_plane_gap,
                    not args.no_typical_targets, not args.ignore_board_rules)
    try:
        board = open_board(args.board, args.kicad_cli)
        if args.power_template:
            with args.power_template.open("x", encoding="utf-8") as file:  # never replace one that is filled in
                file.write(template(board) + "\n")
            print(f"Power file written to {args.power_template}. Fill in the currents, then run the checks again.")
            return 0
        results = check_signals(board, limits, args.impedance)
        power_file = args.power or args.board.with_suffix(".power.json")
        power = check_power(board, read_setup(power_file, board)) if args.power or power_file.exists() else []
        if args.html:
            args.html.write_text(html_report(board, args.board.name, results, limits, power), encoding="utf-8")
    except (BoardError, PowerFileError, OSError) as error:
        print(f"sipi: {error}", file=sys.stderr)
        return 2
    print(text_report(board, results, limits, power))
    if any(r.routed and r.target is None for r in results):
        print("\nSome signals have no target impedance. Give one with --impedance, such as --impedance 'USB*=90'.")
    if not power:
        print("\nPower was not checked. Use --power-template to make the file it needs.")
    if args.html:
        print(f"\nReport written to {args.html}")
    return 1 if any(r.status == "fail" for r in [*results, *power]) else 0
