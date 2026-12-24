"""Read a KiCad board (.kicad_pcb) and its project file (.kicad_pro)."""

import json
import math
import re
from pathlib import Path

from .model import Board, Fill, Pad, Part, StackupLayer, Track, Via, arc_points
from .sexpr import ParseError, child, children, parse, value


class BoardError(ValueError):
    """The file cannot be read as a KiCad board."""


def read_board(path):
    path = Path(path)
    try:
        root = parse(path.read_text(encoding="utf-8"))
    except (ParseError, UnicodeDecodeError) as error:
        raise BoardError(f"{path.name} is not a readable KiCad board: {error}") from error
    if root[0] != "kicad_pcb":
        raise BoardError(f"{path.name} is not a KiCad board")

    # Up to KiCad 9, copper refers to nets by number through a table.
    # KiCad 10 has no table and refers to them by name.
    names = {n[1]: n[2] for n in children(root, "net") if len(n) > 2}

    def net_of(node):
        net = value(node, "net")
        return "" if net is None else names.get(net, net) if names else net

    title_block = child(root, "title_block") or []
    copper = _copper_layers(root)
    board = Board(
        title=value(title_block, "title") or path.stem,
        copper_layers=copper,
        stackup=_stackup(root),
    )
    for node in root:
        if not isinstance(node, list) or not node:
            continue
        kind = node[0]
        if kind in ("segment", "arc"):
            board.tracks.append(Track(
                start=_point(node, "start"),
                end=_point(node, "end"),
                mid=_point(node, "mid") if kind == "arc" else None,
                width=float(value(node, "width")),
                layer=value(node, "layer"),
                net=net_of(node),
            ))
        elif kind == "via":
            board.vias.append(Via(
                at=_point(node, "at"),
                size=float(value(node, "size")),
                drill=float(value(node, "drill", 0)),
                layers=tuple(child(node, "layers")[1:]),
                net=net_of(node),
            ))
        elif kind in ("footprint", "module"):
            part = _part(node)
            board.parts.append(part)
            board.pads += _pads(node, part.reference, net_of, copper)
            board.outline += _outline(node, "fp_", _placement(node))
        elif kind == "zone" and child(node, "keepout") is None:
            fills = _fills(node, net_of(node))
            board.fills += fills
            board.unfilled_zones += not fills
    board.outline += _outline(root, "gr_", lambda p: p)

    used = {i.net for group in (board.tracks, board.vias, board.pads, board.fills)
            for i in group}
    board.nets = sorted((set(names.values()) | used) - {""})
    board.net_classes = _net_classes(path.with_suffix(".kicad_pro"), board.nets)
    return board


def _point(node, name):
    found = child(node, name)
    return float(found[1]), float(found[2])


def _copper_layers(root):
    layers = child(root, "layers") or []
    names = [n[1] for n in layers[1:] if isinstance(n, list) and n[1].endswith(".Cu")]

    def order(name):
        if name == "F.Cu":
            return 0
        if name == "B.Cu":
            return math.inf
        return int(re.sub(r"\D", "", name) or 0)

    return sorted(names, key=order)


def _stackup(root):
    stackup = child(child(root, "setup") or [], "stackup") or []
    result = []
    for node in children(stackup, "layer"):
        kind = value(node, "type", "")
        if kind == "copper":
            kind = "copper"
        elif kind.endswith("Solder Mask"):
            kind = "mask"
        elif node[1].startswith("dielectric"):
            kind = "dielectric"
        else:
            continue
        # A dielectric can hold several sheets, separated by "addsublayer".
        sheets = [[]]
        for item in node[2:]:
            if item == "addsublayer":
                sheets.append([])
            else:
                sheets[-1].append(item)
        for sheet in sheets:
            result.append(StackupLayer(
                name=node[1],
                kind=kind,
                thickness=_number(value(sheet, "thickness")),
                material=value(sheet, "material", ""),
                epsilon_r=_number(value(sheet, "epsilon_r")),
                loss_tangent=_number(value(sheet, "loss_tangent")),
            ))
    return result


def _number(text):
    return None if text is None else float(text)


def _placement(footprint):
    """A function that turns footprint coordinates into board coordinates."""
    at = child(footprint, "at")
    x, y = float(at[1]), float(at[2])
    angle = math.radians(float(at[3])) if len(at) > 3 else 0.0
    cos, sin = math.cos(angle), math.sin(angle)
    return lambda p: (x + p[0] * cos + p[1] * sin, y - p[0] * sin + p[1] * cos)


def _part(footprint):
    texts = {n[1].lower(): n[2] for n in children(footprint, "fp_text") + children(footprint, "property")}
    return Part(
        reference=texts.get("reference", ""),
        value=texts.get("value", ""),
        package=footprint[1].split(":")[-1],
        at=_point(footprint, "at"),
    )


def _pads(footprint, reference, net_of, copper):
    place = _placement(footprint)
    pads = []
    for node in children(footprint, "pad"):
        listed = (child(node, "layers") or ["layers"])[1:]
        layers = tuple(
            c for c in copper
            if c in listed or "*.Cu" in listed or ("F&B.Cu" in listed and c in ("F.Cu", "B.Cu"))
        )
        if not layers:
            continue
        size, at = child(node, "size"), child(node, "at")
        # A slot is written (drill oval width height).
        drill = [float(d) for d in (child(node, "drill") or [])[1:] if isinstance(d, str) and d != "oval"]
        pads.append(Pad(
            footprint=reference,
            number=node[1],
            at=place(_point(node, "at")),
            size=(float(size[1]), float(size[2])),
            layers=layers,
            net=net_of(node),
            angle=float(at[3]) if len(at) > 3 else 0.0,
            drill=min(drill, default=0.0),
            function=value(node, "pinfunction", ""),
        ))
    return pads


def _fills(zone, net):
    fills = []
    for node in children(zone, "filled_polygon"):
        points = []
        for item in child(node, "pts")[1:]:
            if item[0] == "xy":
                points.append((float(item[1]), float(item[2])))
            elif item[0] == "arc":
                points += arc_points(*(_point(item, n) for n in ("start", "mid", "end")))
        if points:
            fills.append(Fill(value(node, "layer") or value(zone, "layer"), net, points))
    return fills


def _outline(parent, prefix, place):
    lines = []
    for node in parent:
        if not isinstance(node, list) or not node or value(node, "layer") != "Edge.Cuts":
            continue
        shape = node[0]
        if shape == prefix + "line":
            points = [_point(node, "start"), _point(node, "end")]
        elif shape == prefix + "rect":
            (x0, y0), (x1, y1) = _point(node, "start"), _point(node, "end")
            points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        elif shape == prefix + "arc" and child(node, "mid"):
            points = arc_points(*(_point(node, n) for n in ("start", "mid", "end")))
        elif shape == prefix + "circle":
            (cx, cy), edge = _point(node, "center"), _point(node, "end")
            r = math.dist((cx, cy), edge)
            points = [(cx + r * math.cos(a), cy + r * math.sin(a))
                      for a in (math.radians(d) for d in range(0, 361, 10))]
        elif shape == prefix + "poly":
            points = [(float(p[1]), float(p[2])) for p in children(child(node, "pts"), "xy")]
            points.append(points[0])
        else:
            continue
        lines.append([place(p) for p in points])
    return lines


def _net_classes(project, nets):
    if not project.is_file():
        return {}
    try:
        settings = json.loads(project.read_text(encoding="utf-8")).get("net_settings") or {}
    except ValueError as error:
        raise BoardError(f"{project.name} is not a readable KiCad project: {error}") from error
    result = {}
    for rule in settings.get("netclass_patterns") or []:
        # KiCad patterns use only * and ? as wildcards; brackets are literal.
        pattern = re.escape(rule["pattern"]).replace(r"\*", ".*").replace(r"\?", ".")
        for net in nets:
            if net not in result and re.fullmatch(pattern, net):
                result[net] = rule["netclass"]
    for net, assigned in (settings.get("netclass_assignments") or {}).items():
        result[net] = assigned if isinstance(assigned, str) else ", ".join(assigned)
    return result
