"""Command line: python -m sipi board.kicad_pcb"""

import argparse
import sys
from pathlib import Path

from .kicad import BoardError, read_board
from .report import html_report, text_report
from .signal import Limits, check_signals


def main(argv=None):
    parser = argparse.ArgumentParser(prog="sipi", description="Check the fast signals on a KiCad board.")
    parser.add_argument("board", type=Path, help="a .kicad_pcb file")
    parser.add_argument("--html", type=Path, metavar="FILE", help="also write a web page report")
    parser.add_argument("--tolerance", type=float, default=Limits.tolerance, metavar="PERCENT",
                        help="allowed impedance error (default %(default)g)")
    parser.add_argument("--max-skew", type=float, default=Limits.skew, metavar="PS",
                        help="allowed mismatch within a pair, in picoseconds (default %(default)g)")
    parser.add_argument("--max-plane-gap", type=float, default=Limits.plane_gap, metavar="MM",
                        help="allowed track length without a plane (default %(default)g)")
    args = parser.parse_args(argv)
    limits = Limits(args.tolerance, args.max_skew, args.max_plane_gap)
    try:
        board = read_board(args.board)
        results = check_signals(board, limits)
        if args.html:
            args.html.write_text(html_report(board, args.board.name, results, limits), encoding="utf-8")
    except (BoardError, OSError) as error:
        print(f"sipi: {error}", file=sys.stderr)
        return 2
    print(text_report(board, results, limits))
    if args.html:
        print(f"\nReport written to {args.html}")
    return 1 if any(r.status == "fail" for r in results) else 0
