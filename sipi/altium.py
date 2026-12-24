"""Read an Altium board (.PcbDoc).

KiCad's command line converts the board, and this module puts back what the
conversion leaves out: internal planes, dielectric constants of layers without
a material name, the solder mask, the declared differential pairs and Altium's
coordinates. It also reads the net classes and the length rules for pairs.
"""

import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import replace
from pathlib import Path

import olefile

from .kicad import BoardError, read_board
from .signal import target_impedance

MIL = 0.0254
OLDEST_KICAD = 10  # the first version whose command line imports boards
TIMEOUT = 600  # seconds


def open_board(path, kicad_cli=None):
    """Read a KiCad or an Altium board, whichever the file is."""
    path = Path(path)
    return read_altium(path, kicad_cli) if path.suffix.lower() == ".pcbdoc" else read_board(path)


def read_altium(path, kicad_cli=None):
    path = Path(path)
    if not path.is_file():
        raise BoardError(f"{path} does not exist")
    if not olefile.isOleFile(str(path)):
        raise BoardError(f"{path.name} is not a binary Altium board. Save it from Altium as a PCB Binary File")
    command = kicad_cli or find_kicad_cli()
    with tempfile.TemporaryDirectory(prefix="sipi-") as folder:
        converted = Path(folder) / f"{path.stem}.kicad_pcb"
        _convert(command, path, converted)
        board = read_board(converted)
        if board.unfilled_zones:
            _fill_planes(command, converted, board)
    with olefile.OleFileIO(str(path)) as file:
        settings = {}
        for record in _records(file, "Board6"):
            settings.update(record)
        restore_stackup(board, settings)
        board.pairs = [
            (r["NAME"], r["POSITIVENETNAME"], r["NEGATIVENETNAME"])
            for r in _records(file, "DifferentialPairs6")
            if r.get("NAME") and r.get("POSITIVENETNAME") and r.get("NEGATIVENETNAME")
        ]
        classes = _records(file, "Classes6")
        restore_net_classes(board, classes)
        rules = _records(file, "Rules6", "<HI")
        read_length_rules(board, rules, classes)
        read_size_rules(board, rules, classes)
        board.origin = _origin(board, settings, _records(file, "Components6"))
    if board.origin:
        board.program = "Altium"
    return board


def find_kicad_cli():
    """The newest kicad-cli in its usual places."""
    on_path = shutil.which("kicad-cli")
    if on_path:
        return on_path
    if sys.platform == "win32":
        folders = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("LOCALAPPDATA", "") + r"\Programs"]
        found = [f for folder in folders for f in Path(folder).glob("KiCad/*/bin/kicad-cli.exe")]
    else:
        found = list(Path("/Applications").glob("KiCad*/KiCad.app/Contents/MacOS/kicad-cli"))

    def version(file):
        return [int(n) for n in re.findall(r"\d+", str(file))]

    if not found:
        raise BoardError(f"reading an Altium board needs KiCad {OLDEST_KICAD} or newer, which is free. "
                         "If it is installed, give its kicad-cli program with --kicad-cli")
    return str(max(found, key=version))


def _convert(command, source, target):
    version = _run([command, "version"]).stdout.strip()
    number = re.match(r"\d+", version)
    if not number or int(number[0]) < OLDEST_KICAD:
        raise BoardError(f"reading an Altium board needs KiCad {OLDEST_KICAD} or newer, but {command} is {version or 'unknown'}")
    done = _run([command, "pcb", "import", "--format", "altium", "--output", str(target), str(source.resolve())])
    if done.returncode or not target.is_file():
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise BoardError(f"KiCad could not convert {source.name}" + (f": {lines[-1]}" if lines else ""))


def _fill_planes(command, converted, board):
    """Fill Altium's internal planes, which are drawn as openings and arrive empty.

    Areas that did arrive filled keep the shape that Altium gave them.
    """
    filled = {(f.layer, f.net) for f in board.fills}
    report = converted.with_suffix(".rpt")
    done = _run([command, "pcb", "drc", "--refill-zones", "--save-board", "--output", str(report), str(converted)])
    if done.returncode:
        return  # the report then warns that these areas are empty
    again = read_board(converted)
    board.fills += [f for f in again.fills if (f.layer, f.net) not in filled]
    board.unfilled_zones = again.unfilled_zones


def _run(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=TIMEOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # no console flash on Windows
    except OSError as error:
        raise BoardError(f"cannot run {command[0]}: {error}") from error
    except subprocess.TimeoutExpired as error:
        raise BoardError(f"KiCad took longer than {TIMEOUT // 60} minutes") from error


def _records(file, section, header="<I"):
    """The text records of a section, each as a dictionary. The header ends with the record's size."""
    if not file.exists(f"{section}/Data"):
        return []
    data, records, at = file.openstream(f"{section}/Data").read(), [], 0
    start = struct.calcsize(header)
    while at + start <= len(data):
        *_, size = struct.unpack_from(header, data, at)
        records.append(fields(data[at + start:at + start + size].decode("cp1252", "replace")))
        at += start + size
    return records


def fields(text):
    return dict(part.split("=", 1) for part in text.rstrip("\0\r\n").split("|") if "=" in part)


def _length(text):
    """Millimetres from text such as "7.874mil"."""
    match = re.fullmatch(r"\s*(-?[\d.]+(?:E[+-]?\d+)?)\s*(mil|mm)\s*", text or "", re.I)
    return float(match[1]) * (MIL if match[2].lower() == "mil" else 1.0) if match else None


def layer_stack(settings):
    """(kind, thickness, dielectric constant) for each layer from the top."""
    numbers = sorted({int(m[1]) for m in (re.match(r"V9_STACK_LAYER(\d+)_NAME$", k) for k in settings) if m})
    stack = []
    for number in numbers:
        def get(name, number=number):
            return settings.get(f"V9_STACK_LAYER{number}_{name}")
        if get("COPTHICK"):
            stack.append(("copper", _length(get("COPTHICK")), None))
        elif get("DIELHEIGHT"):
            kind = "mask" if get("DIELTYPE") == "3" else "dielectric"
            stack.append((kind, _length(get("DIELHEIGHT")), _positive(get("DIELCONST"))))
    if stack:
        return stack
    # Older files chain the copper layers, each with the dielectric below it.
    number, seen = "1", set()
    while number not in seen and settings.get(f"LAYER{number}NAME"):
        seen.add(number)
        following = settings.get(f"LAYER{number}NEXT", "0")
        stack.append(("copper", _length(settings.get(f"LAYER{number}COPTHICK")), None))
        if following != "0":
            stack.append(("dielectric", _length(settings.get(f"LAYER{number}DIELHEIGHT")),
                          _positive(settings.get(f"LAYER{number}DIELCONST"))))
        number = following
    return stack


def _positive(text):
    try:
        return float(text) if float(text) > 0 else None
    except (TypeError, ValueError):
        return None


def restore_stackup(board, settings):
    """Fill in what is missing, if both files list the same layers."""
    stack = layer_stack(settings)
    inside = [s for s in stack if s[0] != "mask"]
    places = [i for i, s in enumerate(board.stackup) if s.kind != "mask"]
    if [s[0] for s in inside] == [board.stackup[i].kind for i in places]:
        for (_, thickness, constant), i in zip(inside, places):
            layer = board.stackup[i]
            board.stackup[i] = replace(layer, thickness=layer.thickness or thickness,
                                       epsilon_r=layer.epsilon_r or constant)
    # The conversion gives every solder mask the same thickness.
    masks = [s for s in stack if s[0] == "mask"]
    places = [i for i, s in enumerate(board.stackup) if s.kind == "mask"]
    if len(masks) == len(places):
        for (_, thickness, constant), i in zip(masks, places):
            layer = board.stackup[i]
            board.stackup[i] = replace(layer, thickness=thickness or layer.thickness,
                                       epsilon_r=constant or layer.epsilon_r)


def _members(classes, kind, pairs):
    """Nets of each class of the kind, "0" for nets and "6" for pairs, by class name."""
    found = {}
    for record in classes:
        if record.get("KIND") == kind and record.get("NAME") and record.get("SUPERCLASS") != "TRUE":
            names = [v for k, v in record.items() if re.fullmatch(r"M\d+", k)]
            found[record["NAME"]] = names if kind == "0" else [n for name in names for n in pairs.get(name, ())]
    return found


def restore_net_classes(board, classes):
    """Give each net its class. One that names an impedance wins, because a net can have several."""
    pairs = {name: nets for name, *nets in board.pairs}
    groups = [*_members(classes, "6", pairs).items(), *_members(classes, "0", pairs).items()]
    for name, nets in sorted(groups, key=lambda g: target_impedance(g[0]) is None):
        for net in nets:
            board.net_classes.setdefault(net, name)


def read_length_rules(board, rules, classes):
    """The mismatch that the board's own rules allow within each pair.

    As in Altium, the enabled rule with the lowest priority number that covers
    a net decides.
    """
    pairs = {name: nets for name, *nets in board.pairs}
    rules = [r for r in rules if r.get("RULEKIND") == "MatchedLengths" and r.get("ENABLED") == "TRUE"
             and r.get("CHECKNETSINDIFFPAIR") == "TRUE"]
    unread = []
    for rule in sorted(rules, key=lambda r: int(r.get("PRIORITY") or 0)):
        limit = _length(rule.get("TOLERANCE"))
        nets = _scope(rule.get("SCOPE1EXPRESSION", ""), pairs, classes)
        if limit is None or nets is None or rule.get("SCOPE2EXPRESSION", "All") != "All":
            unread.append(rule.get("NAME", "unnamed"))
            continue
        for net in nets:
            board.length_limits.setdefault(net, round(limit, 4))
    if unread:
        board.warnings.append(f"These Altium length rules could not be read, so check their pairs in Altium: {', '.join(unread)}.")


def read_size_rules(board, rules, classes):
    """The widths and gaps that the board's own rules allow for each pair.

    They only colour suggestions, so a rule that cannot be read is passed over.
    """
    pairs = {name: nets for name, *nets in board.pairs}
    rules = [r for r in rules if r.get("RULEKIND") == "DiffPairsRouting" and r.get("ENABLED") == "TRUE"]
    layers = board.copper_layers
    for rule in sorted(rules, key=lambda r: int(r.get("PRIORITY") or 0)):
        nets = _scope(rule.get("SCOPE1EXPRESSION", ""), pairs, classes) or ()
        for i, layer in enumerate(layers):
            name = "TOPLAYER" if i == 0 else "BOTTOMLAYER" if i == len(layers) - 1 else f"MIDLAYER{i}"
            sizes = {"width": (_length(rule.get(f"{name}_MINWIDTH")), _length(rule.get(f"{name}_MAXWIDTH"))),
                     "gap": (_length(rule.get(f"{name}_MINGAP") or rule.get("MINLIMIT")),
                             _length(rule.get(f"{name}_MAXGAP") or rule.get("MAXLIMIT")))}
            sizes = {k: v for k, v in sizes.items() if None not in v}
            for net in nets:
                board.size_limits.setdefault((net, layer), sizes)


def _scope(expression, pairs, classes):
    """The nets of pairs that a rule's scope covers, or None if it uses anything more than is known here."""
    everything = {n for nets in pairs.values() for n in nets}
    groups = {
        "innet": {n: [n] for n in everything},
        "innetclass": _members(classes, "0", pairs),
        "indifferentialpair": pairs,
        "indifferentialpairclass": _members(classes, "6", pairs),
    }
    covered = set()
    for part in re.split(r"\s+or\s+|\|\|", expression, flags=re.I):
        part = part.strip()
        while part.startswith("(") and part.endswith(")"):
            part = part[1:-1].strip()
        if part.lower() in ("all", "inanydifferentialpair"):
            return everything
        match = re.fullmatch(r"(\w+)\s*\(\s*'([^']*)'\s*\)", part)
        if not match or match[1].lower() not in groups:
            return None
        pattern = re.compile(re.escape(match[2]).replace(r"\*", ".*").replace(r"\?", "."), re.I)
        for name, nets in groups[match[1].lower()].items():
            if pattern.fullmatch(name):
                covered |= set(nets)
    return covered & everything


def _origin(board, settings, components):
    """Where Altium's origin lies on the converted board, or None.

    KiCad moves the board to the middle of its page. Parts give the shift.
    """
    parts = {p.reference: p for p in board.parts if p.reference}
    shifts = Counter()
    for component in components:
        part = parts.get(component.get("SOURCEDESIGNATOR"))
        x, y = _length(component.get("X")), _length(component.get("Y"))
        if part and x is not None and y is not None:
            shifts[round(part.at[0] - x, 2), round(part.at[1] + y, 2)] += 1
    if not shifts:
        return None
    (dx, dy), count = shifts.most_common(1)[0]
    if count < min(3, len(components)):
        return None  # chance matches only
    return dx + (_length(settings.get("ORIGINX")) or 0.0), dy - (_length(settings.get("ORIGINY")) or 0.0)
