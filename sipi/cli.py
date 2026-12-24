"""Command line: python -m sipi board.kicad_pcb"""

import argparse
import sys
from pathlib import Path

from .altium import open_board
from .factories import FACTORIES, FactoryError, apply_factory, compare_layers, find_factory
from .kicad import BoardError
from .marks import write_marks
from .power import PowerFileError, check_power, read_setup, template
from .report import about, html_report, report_tables, text_report
from .review import (CHECKS, AcceptedFileError, accept, accepted_file, check_older, compare,
                     find_problems, read_accepted, review)
from .share import ShareError, write_pdf, write_spreadsheet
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


def _positive(text):
    value = float(text)
    if not value > 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not above 0")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="sipi", description="Check the fast signals and the power rails on a circuit board.")
    parser.add_argument("board", type=Path, help="a KiCad .kicad_pcb file or an Altium .PcbDoc file")
    parser.add_argument("--html", type=Path, metavar="FILE", help="also write a web page report")
    parser.add_argument("--pdf", type=Path, metavar="FILE", help="also save the report as PDF, which needs Edge or Chrome")
    parser.add_argument("--xlsx", type=Path, metavar="FILE", help="also save every table in a spreadsheet file")
    parser.add_argument("--tolerance", type=float, default=Limits.tolerance, metavar="PERCENT",
                        help="allowed impedance error (default %(default)g)")
    parser.add_argument("--impedance", type=_target, action="append", default=[], metavar="SIGNAL=OHMS",
                        help="target for a signal or net, with * as a wildcard; may be repeated")
    parser.add_argument("--max-skew", type=float, default=Limits.skew, metavar="PS",
                        help="allowed mismatch within a pair, in picoseconds (default %(default)g)")
    parser.add_argument("--max-plane-gap", type=float, default=Limits.plane_gap, metavar="MM",
                        help="allowed track length without a plane (default %(default)g)")
    parser.add_argument("--data-rate", type=_positive, default=Limits.data_rate, metavar="GBPS",
                        help="fastest signal on the board, in gigabits per second; sets how fast neighbours switch "
                             "and how much unused via is allowed (default %(default)g)")
    parser.add_argument("--max-crosstalk", type=float, default=Limits.crosstalk, metavar="PERCENT",
                        help="allowed crosstalk, as a share of the neighbours' voltage (default %(default)g)")
    parser.add_argument("--max-return-via", type=float, default=Limits.return_via, metavar="MM",
                        help="allowed distance from a signal's via to one for its return current (default %(default)g)")
    parser.add_argument("--width-variation", type=float, default=Limits.width_variation, metavar="PERCENT",
                        help="how far the factory's track widths can be off (default %(default)g)")
    parser.add_argument("--height-variation", type=float, default=Limits.height_variation, metavar="PERCENT",
                        help="how far the thickness of the insulation can be off (default %(default)g)")
    parser.add_argument("--no-typical-targets", action="store_true",
                        help="do not assume a target from names such as USB or HDMI")
    parser.add_argument("--ignore-board-rules", action="store_true",
                        help="use --max-skew even where an Altium board has its own length rule")
    parser.add_argument("--power", type=Path, metavar="FILE",
                        help="power file (default: the board's name with .power.json, if it exists)")
    parser.add_argument("--power-template", type=Path, metavar="FILE",
                        help="write a power file to fill in, then stop")
    parser.add_argument("--compare", type=Path, metavar="OLDER",
                        help="an older version of the board; the report then starts with what changed")
    parser.add_argument("--accept", nargs=3, action="append", default=[], metavar=("WHERE", "CHECK", "REASON"),
                        help="accept a problem, such as --accept USB Crosstalk 'short run'; an empty reason takes it "
                             "back. Checks: " + ", ".join(CHECKS))
    parser.add_argument("--accepted", type=Path, metavar="FILE",
                        help="list of accepted problems (default: the board's name with .accepted.json)")
    parser.add_argument("--factory", metavar="NAME",
                        help="check the board with this factory's layers. Names: " + "; ".join(f.name for f in FACTORIES))
    parser.add_argument("--marks", type=Path, metavar="FILE",
                        help="also write where the open problems are, which the KiCad button uses")
    parser.add_argument("--kicad-cli", metavar="FILE",
                        help="KiCad's kicad-cli program, which converts Altium boards (default: look for it)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")  # Windows would use its own encoding for files and pipes
    limits = Limits(args.tolerance, args.max_skew, args.max_plane_gap,
                    not args.no_typical_targets, not args.ignore_board_rules,
                    args.max_crosstalk, args.data_rate, args.max_return_via,
                    args.width_variation, args.height_variation)
    try:
        board = open_board(args.board, args.kicad_cli)
        if args.power_template:
            with args.power_template.open("x", encoding="utf-8") as file:  # never replace one that is filled in
                file.write(template(board) + "\n")
            print(f"Power file written to {args.power_template}. Fill in the currents, then run the checks again.")
            return 0
        factory = args.factory and find_factory(args.factory)
        if factory:
            own, board = check_signals(board, limits, args.impedance), apply_factory(board, factory)
        results = check_signals(board, limits, args.impedance)
        power_file = args.power or args.board.with_suffix(".power.json")
        power = check_power(board, read_setup(power_file, board)) if args.power or power_file.exists() else []
        accepted = args.accepted or accepted_file(args.board)
        for where, check, reason in args.accept:
            problem = next((p for p in find_problems(results, limits, power)
                            if p.where == where and p.check.lower() == check.lower()), None)
            if not problem:
                raise AcceptedFileError(f"there is no {check} problem on {where} to accept")
            accept(accepted, problem, reason.strip() or None)
        checked = results, power
        results, power, reviewed = review(results, limits, power, read_accepted(accepted))
        if factory:
            reviewed.layers = compare_layers(factory, own, results)
        if args.compare:
            older = open_board(args.compare, args.kicad_cli)
            if factory and factory.copper_count == len(older.copper_layers):
                older = apply_factory(older, factory)
            older, reviewed.older_note = check_older(older, limits, args.impedance,
                                                     [power_file, args.compare.with_suffix(".power.json")] if power else [])
            reviewed.older = args.compare.name
            reviewed.changes, reviewed.unchanged = compare(older, checked, limits)
        if args.html or args.pdf:
            page = html_report(board, args.board.name, results, limits, power, reviewed)
        if args.html:
            args.html.write_text(page, encoding="utf-8")
        if args.pdf:
            write_pdf(args.pdf, page)
        if args.xlsx:
            write_spreadsheet(args.xlsx, board.title, about(board, args.board.name),
                              report_tables(board, results, limits, power, reviewed))
        if args.marks:
            write_marks(args.marks, args.board.name, board, results, reviewed)
    except (AcceptedFileError, BoardError, FactoryError, PowerFileError, ShareError, OSError) as error:
        print(f"sipi: {error}", file=sys.stderr)
        return 2
    print(text_report(board, results, limits, power, reviewed))
    if any(r.routed and r.target is None for r in results):
        print("\nSome signals have no target impedance. Give one with --impedance, such as --impedance 'USB*=90'.")
    if not power:
        print("\nPower was not checked. Use --power-template to make the file it needs.")
    for file in filter(None, (args.html, args.pdf, args.xlsx)):
        print(f"\nReport written to {file}")
    return 1 if any(r.status == "fail" for r in [*results, *power, *getattr(power, "currents", ())]) else 0
