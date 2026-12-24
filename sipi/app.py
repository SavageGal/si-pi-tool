"""The desktop app: python -m sipi.app [board] [--marks FILE]

The window shows app.html. The page calls the methods of Api, and each one
returns plain data, with "error" set when something needs the user's attention.
"""

import argparse
import functools
import json
import os
import shutil
import sys
import tempfile
import threading
import traceback
import webbrowser
from pathlib import Path

# One thread is just as fast for these small problems, and leaves the computer responsive.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from . import __version__  # noqa: E402
from .altium import OLDEST_KICAD, find_kicad_cli, open_board  # noqa: E402
from .analysis import find_pairs  # noqa: E402
from .kicad import BoardError  # noqa: E402
from .marks import write_marks  # noqa: E402
from .power import PowerFileError, check_power, read_setup, template  # noqa: E402
from .report import about, html_report, report_tables  # noqa: E402
from .review import AcceptedFileError, accept, accepted_file, check_older, compare, find_problems, read_accepted, review  # noqa: E402
from .factories import FACTORIES, Factory, FactoryError, apply_factory, compare_layers, own_layers  # noqa: E402
from .interfaces import interface_of  # noqa: E402
from .share import ShareError, write_pdf, write_spreadsheet  # noqa: E402
from .signal import Limits, check_signals, target_impedance  # noqa: E402

KICAD_PAGE = "https://www.kicad.org/download/"
BOARD_TYPES = {".kicad_pcb": "KiCad", ".pcbdoc": "Altium"}
SAMPLE = "hdmi-mipi-bridge"
REPORTS = {"pdf": "PDF (*.pdf)", "xlsx": "Spreadsheet (*.xlsx)", "html": "Web page (*.html)"}
TYPED = "the layers you typed in"
KINDS = ("sources", "regulators", "series", "loads")
# What tells one row from another, and what a row cannot be used without.
KEYS = {"sources": ("part", "net"), "regulators": ("part", "output"), "series": ("part",), "loads": ("part", "net")}
NEEDED = {"sources": ("volts", "voltage"), "regulators": ("volts", "voltage"), "series": ("ohms", "resistance")}


def power_rows(board, path):
    """The rows to show: the saved power file's, then what else the board suggests.

    Suggestions the saved file leaves out come back unticked, so that taking a
    row out is never final.
    """
    suggested = json.loads(template(board))
    saved = {}
    if path.exists():
        read_setup(path, board)  # reports mistakes in words
        saved = json.loads(path.read_text(encoding="utf-8"))
    rows = {}
    for kind in KINDS:
        def key(row):
            return tuple(row.get(k) for k in KEYS[kind])
        kept = saved.get(kind, [])
        known = {key(r) for r in kept}
        rows[kind] = [dict(r, used=True) for r in kept]
        rows[kind] += [dict(r, used=not saved) for r in suggested.get(kind, []) if key(r) not in known]
    extra = {k: v for k, v in (saved or suggested).items() if k not in KINDS}
    return rows, extra


def power_text(rows, extra):
    """The power file for the ticked rows."""
    data = dict(extra)
    for kind in KINDS:
        data[kind] = [{k: v for k, v in r.items() if k != "used"} for r in rows[kind] if r["used"]]
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


def missing_values(rows):
    """Ticked rows that lack a value the power checks cannot do without, in words."""
    found = []
    for kind, (field, word) in NEEDED.items():
        parts = sorted({r["part"] for r in rows[kind] if r["used"] and r.get(field) is None})
        if parts:
            found.append(f"the {word} of {', '.join(parts)}")
    return found


def assumed_targets(board):
    """Interfaces recognised by name where the board gives no target, with their signals."""
    found = {}
    for pair in find_pairs(board):
        interface = interface_of(pair.name, pair.positive.net, pair.negative.net)
        if interface and pair.positive.length and pair.negative.length and not target_impedance(pair.net_class):
            found.setdefault(interface, []).append(pair.name)
    return [{"name": i.name, "ohms": f"{i.low:g}" + (f" to {i.high:g}" if i.high > i.low else ""), "signals": names}
            for i, names in found.items()]


def _guarded(method):
    """Turn failures into a message for the page, and run one call at a time."""
    @functools.wraps(method)
    def call(self, *args):
        with self._lock:
            try:
                return method(self, *args)
            except (AcceptedFileError, BoardError, FactoryError, PowerFileError, ShareError) as error:
                return {"error": str(error)}
            except OSError as error:
                return {"error": f"{error.strerror or error}: {error.filename or ''}".rstrip(": ")}
            except Exception:
                return {"error": "Something went wrong that this app did not expect.", "detail": traceback.format_exc()}
    return call


class Api:
    def __init__(self, first_board=None, data=None, examples=None, marks=None):
        # pywebview offers every public attribute to the page, so state is private.
        self._window = None
        self._lock = threading.RLock()
        self._first = first_board
        self._marks = marks  # a file the Altium script reads to mark the problems on the board
        self._data = data or _data_folder()
        self._examples = examples or _examples_folder()
        self._board = self._path = self._report = self._signals = self._own = self._tables = None
        self._older = self._older_checked = None  # (path, board), and (limits, targets, rows), result
        self._problems = []

    @_guarded
    def start(self):
        return {"version": __version__, "recent": self._recent(), "sample": self._examples is not None,
                "first": str(self._first) if self._first else None, "limits": vars(Limits())}

    @_guarded
    def choose_board(self):
        import webview
        patterns = ";".join(f"*{ending}" for ending in BOARD_TYPES)
        chosen = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=(f"Circuit boards ({patterns})",))
        return {"path": chosen[0] if chosen else None}

    @_guarded
    def open_sample(self):
        """Open a copy, because saving must not change the app's own files."""
        folder = self._data / f"sample-{__version__}"
        shutil.copytree(self._examples / SAMPLE, folder, dirs_exist_ok=True,
                        ignore=lambda _, names: [n for n in names if (folder / n).exists()])
        return self.open_board(str(next(folder.glob("*.kicad_pcb"))))

    @_guarded
    def open_board(self, path):
        path = Path(path)
        board = self._read(path)
        if isinstance(board, dict):
            return board
        note = None
        try:
            rows, extra = power_rows(board, self._power_file(path))
        except PowerFileError as error:
            # The board is still worth showing. Saving is off, so the file stays as it is.
            rows, extra, note = {kind: [] for kind in KINDS}, None, str(error)
        self._board, self._path, self._signals, self._report = board, path, None, None
        self._own = self._tables = None
        self._older = self._older_checked = None
        self._problems = []
        self._remember(path)
        return {"path": str(path), "file": path.name, "title": board.title, "rows": rows, "extra": extra,
                "values": {p.reference: p.value for p in board.parts}, "powerNote": note,
                "targets": self._stored("targets.json", {}).get(str(path), []),
                "factories": [{"name": f.name, "layers": f.layers} for f in FACTORIES if f.copper_count == len(board.copper_layers)],
                "copper": board.copper_layers, "layers": own_layers(board),
                "factory": self._stored("factories.json", {}).get(str(path)),
                "signals": sorted({p.name for p in find_pairs(board)}), "assumed": assumed_targets(board),
                "rules": sorted(set(board.length_limits.values())),
                "powerFile": self._power_file(path).name, "saved": self._power_file(path).exists()}

    def _read(self, path):
        """The board, or a message for the page when KiCad is needed first."""
        if path.suffix.lower() not in BOARD_TYPES:
            raise BoardError(f"{path.name} is not a board. Choose a KiCad .kicad_pcb or an Altium .PcbDoc file.")
        kicad = None
        if path.suffix.lower() == ".pcbdoc":
            kicad = self._kicad()
            if not kicad:
                return {"needsKicad": f"The app uses KiCad {OLDEST_KICAD} or newer to read Altium boards. It is free, "
                                      "and it was not found on this computer."}
        return open_board(path, kicad)

    @_guarded
    def compare_with(self, path):
        """Compare every following check with an older version, or with none for an empty path."""
        self._older = self._older_checked = None
        if not path:
            return {"file": None}
        path = Path(path)
        board = self._read(path)
        if isinstance(board, dict):
            return board
        self._older = path, board
        return {"file": path.name}

    @_guarded
    def accept(self, where, check, reason):
        """Accept a problem for a reason, or take that back when there is none."""
        problem = next(p for p in self._problems if (p.where, p.check) == (where, check))
        accept(accepted_file(self._path), problem, reason)
        return {"file": accepted_file(self._path).name}

    def _compare(self, reviewed, checked, limits, targets, rows, extra, factory):
        path, board = self._older
        if factory and factory.copper_count == len(board.copper_layers):
            board = apply_factory(board, factory)
        key = json.dumps([vars(limits), targets, factory and factory.layers, rows if checked[1] else None], sort_keys=True)
        if not self._older_checked or self._older_checked[0] != key:
            with tempfile.TemporaryDirectory() as folder:
                now = Path(folder) / "now.power.json"
                now.write_text(power_text(rows, extra or {}), encoding="utf-8")
                files = [now, self._power_file(path)] if checked[1] else []
                self._older_checked = key, check_older(board, limits, targets, files)
        older, reviewed.older_note = self._older_checked[1]
        reviewed.older = path.name
        reviewed.changes, reviewed.unchanged = compare(older, checked, limits)

    @_guarded
    def check(self, rows, extra, limits, targets=(), factory=None):
        """Run every check and return the report page."""
        targets = [(name.strip(), float(ohms)) for name, ohms in targets]
        self._store_for_board("targets.json", [list(t) for t in targets] or None)
        self._store_for_board("factories.json", factory)
        factory = _factory(factory)
        board = apply_factory(self._board, factory) if factory else self._board
        limits = Limits(**{k: v if isinstance(v, bool) else float(v) for k, v in limits.items()})
        if not self._own or self._own[0] != (limits, targets):
            self._own = (limits, targets), check_signals(self._board, limits, targets)
        if not factory:
            self._signals = self._own
        elif not self._signals or self._signals[0] != (limits, targets, factory):
            self._signals = (limits, targets, factory), check_signals(board, limits, targets)
        results, power, note = self._signals[1], [], None
        gaps = missing_values(rows)
        if extra is None:
            note = "Power was not checked, because the power file has a mistake."
        elif gaps:
            note = (f"Power is not checked yet. Fill in {' and '.join(gaps)}, marked in red on the left, "
                    "or untick the ones that do not apply.")
        elif not any(r["used"] for r in rows["loads"]):
            note = "Power was not checked, because no chip is ticked."
        else:
            try:
                power = check_power(board, self._setup(rows, extra))
            except PowerFileError as error:
                note = f"Power was not checked: {error}."
        checked = results, power
        self._problems = find_problems(results, limits, power)
        results, power, reviewed = review(results, limits, power, read_accepted(accepted_file(self._path)))
        if self._older:
            self._compare(reviewed, checked, limits, targets, rows, extra, factory)
        if factory:
            reviewed.layers = compare_layers(factory, self._own[1], results)
        self._report = html_report(board, self._path.name, results, limits, power, reviewed)
        self._tables = board.title, about(board, self._path.name), report_tables(board, results, limits, power, reviewed)
        marked = None
        if self._marks and self._board.program == "Altium":
            try:
                # Altium's scripts read files in the encoding of the Windows language.
                marked = write_marks(self._marks, self._path.name, self._board, results, reviewed,
                                     "mbcs" if sys.platform == "win32" else "utf-8")
            except OSError as error:
                note = f"{note or ''} The marks for Altium could not be saved: {error.strerror or error}.".strip()

        def row(problem, reason=None):
            return {"where": problem.where, "check": problem.check, "amount": problem.amount, "reason": reason}
        return {"report": self._report, "note": note, "marked": marked,
                "problems": [row(p) for p in reviewed.problems] + [row(*a) for a in reviewed.accepted],
                "failed": sum(r.status == "fail" for r in results) + sum(r.status == "fail" for r in [*power, *getattr(power, "currents", ())]),
                "unknown": sum(r.amps is None for r in power)}

    @_guarded
    def save_power(self, rows, extra):
        target = self._power_file(self._path)
        # Write beside it first, so that a failure cannot leave half a file.
        part = target.with_name(target.name + ".part")
        part.write_text(power_text(rows, extra), encoding="utf-8")
        os.replace(part, target)
        self.set_unsaved(False)
        return {"file": str(target)}

    @_guarded
    def save_report(self, kind="html"):
        """Ask where to, and save the report as one of REPORTS."""
        import webview
        chosen = self._window.create_file_dialog(
            webview.FileDialog.SAVE, directory=str(self._path.parent),
            save_filename=f"{self._path.stem}-report.{kind}", file_types=(REPORTS[kind],))
        if not chosen:
            return {"file": None}
        target = Path(chosen if isinstance(chosen, str) else chosen[0])
        if kind == "pdf":
            write_pdf(target, self._report)
        elif kind == "xlsx":
            write_spreadsheet(target, *self._tables)
        else:
            target.write_text(self._report, encoding="utf-8")
        return {"file": str(target)}

    @_guarded
    def find_kicad(self):
        """Let the user point at KiCad when it is not in a usual place."""
        import webview
        chosen = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("KiCad command line (kicad-cli*)",))
        if chosen:
            self._store("kicad.json", chosen[0])
        return {"found": bool(chosen)}

    def get_kicad(self):
        webbrowser.open(KICAD_PAGE)

    def set_unsaved(self, unsaved):
        """Ask before the window closes while there are unsaved values."""
        if self._window:
            self._window.confirm_close = bool(unsaved)

    def _setup(self, rows, extra):
        """Go through a file, so that values get the same checks as a saved one."""
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / self._power_file(self._path).name
            file.write_text(power_text(rows, extra), encoding="utf-8")
            return read_setup(file, self._board)

    @staticmethod
    def _power_file(path):
        return path.with_suffix(".power.json")

    def _recent(self):
        return [{"path": p, "file": Path(p).name, "folder": str(Path(p).parent)}
                for p in self._stored("recent.json", []) if Path(p).is_file()]

    def _remember(self, path):
        if self._data in path.parents:
            return  # the sample has its own button
        path = str(path.resolve())
        self._store("recent.json", [path, *(r["path"] for r in self._recent() if r["path"] != path)][:6])

    def _store_for_board(self, name, value):
        """Keep what the board's own file has no place for, such as Altium's target impedances."""
        everything = self._stored(name, {})
        if everything.get(str(self._path)) != value:
            everything[str(self._path)] = value
            self._store(name, {k: v for k, v in everything.items() if v is not None})

    def _kicad(self):
        chosen = self._stored("kicad.json", "")
        if chosen and Path(chosen).is_file():
            return chosen
        try:
            return find_kicad_cli()
        except BoardError:
            return None

    def _stored(self, name, default):
        """What the app remembers between runs."""
        try:
            value = json.loads((self._data / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default
        return value if isinstance(value, type(default)) else default

    def _store(self, name, value):
        try:
            self._data.mkdir(parents=True, exist_ok=True)
            (self._data / name).write_text(json.dumps(value), encoding="utf-8")
        except OSError:
            pass  # only a convenience


def _factory(chosen):
    """The factory the page chose: {"name"} of a profile, {"layers"} that were typed in, or None."""
    if not chosen:
        return None
    if "layers" in chosen:
        return Factory(TYPED, [tuple(layer) for layer in chosen["layers"]])
    found = next((f for f in FACTORIES if f.name == chosen["name"]), None)
    if not found:
        raise FactoryError(f"The profile {chosen['name']} is not in this version of the app. Choose another.")
    return found


def _data_folder():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "sipi"


def _examples_folder():
    """The examples beside the package, or inside the packaged program."""
    folder = Path(__file__).resolve().parent.parent / "examples"
    return folder if (folder / SAMPLE).is_dir() else None


def main(argv=None):
    try:
        import webview
    except ImportError:
        print('The app needs one more package: pip install "pywebview>=6"', file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(prog="sipi")
    parser.add_argument("board", type=Path, nargs="?")
    parser.add_argument("--marks", type=Path)
    args = parser.parse_args(argv)
    api = Api(first_board=args.board and args.board.resolve(), marks=args.marks)
    page = Path(__file__).with_name("app.html").read_text(encoding="utf-8")
    port = os.environ.get("SIPI_DEBUG_PORT")  # lets packaging/smoke_test.py drive the window
    if port:
        webview.settings["REMOTE_DEBUGGING_PORT"] = int(port)
    api._window = webview.create_window("sipi", html=page, js_api=api, width=1320, height=860, min_size=(860, 560),
                                       maximized=True)
    webview.start(localization={"global.quitConfirmation": "Your chip currents are not saved. Close anyway?"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
