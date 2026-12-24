"""Turn a board into a text summary or a self-contained web page."""

import math
from html import escape

from .analysis import find_pairs, find_rails, ground_area
from .factories import READ_ON
from .model import arc_points
from .decoupling import BAND, FAR, KEPT, RIPPLE, SPAN, STEP
from .review import Review, find_problems

LENGTH_NOTE = ("Length is all the track on each net, including any branches. "
               "It leaves out the height of vias and stops at series parts.")


def _num(value, digits=2, unit=""):
    return "not given" if value is None else f"{value:.{digits}f}{unit}"


def _routed(copper):
    return _num(copper.length, 3) if copper.length else "no track"


def _grouped(problems):
    """(signals, text) pairs, with the signals that share a text together."""
    found = {}
    for p in problems:
        for text in p.texts:
            found.setdefault(text, []).append(p.where)
    return [(", ".join(names), text) for text, names in found.items()]


def problems(results, limits, power=()):
    """Every failed check in words, with the signals that share it."""
    return _grouped(find_problems(results, limits, power))


def _notes(results, limits):
    for r in results:
        if r.target and r.impedance_status == "pass":
            share = limits.tolerance / 100
            if (r.factory_low < r.target * (1 - share) or r.factory_high > (r.target_high or r.target) * (1 + share)):
                yield r.name, ("impedance passes as drawn, but the factory's usual variation can move it out of tolerance. "
                               "Ask the factory for controlled impedance")
        for note in (r.impedance_note and f"impedance: {r.impedance_note}", r.skew_note and f"length: {r.skew_note}"):
            if note:
                yield r.name, note
        if r.interface and r.routed:
            yield r.name, (f"no target is given, so {r.target_text} ohm is assumed, which is typical for {r.interface}. "
                           "Give the real target if your design uses another")
        if r.length_limit is not None and r.routed:
            yield r.name, f"the board's own rules allow a length mismatch of {r.length_limit:g} mm"
        if r.layer_changes and r.stub is None:
            yield r.name, "unused via length is not checked, because the stackup is not complete"
        planes = [f"{net} for {length:.1f} mm" for net, length in r.power_reference.items() if length >= 1]
        if planes:
            yield r.name, (f"return current uses {', '.join(planes)}, "
                           "so it needs capacitors from there to ground nearby")


def _signal_table(results, limits):
    def share(r):
        return "-" if r.within is None else f"{100 * r.within:.0f}%"

    routed = [r for r in results if r.routed]
    note = (f"Impedance passes within {limits.tolerance:g}% of the target. It is the middle value "
            "along the track, and the range leaves out the extreme 5% at each end. "
            f"After the factory it is the middle value with track widths up to {limits.width_variation:g}% and insulation up to "
            f"{limits.height_variation:g}% off, which is usual without controlled impedance. "
            f"Lengths pass within {limits.skew:g} ps, or within the board's own rule where it has one. Planes pass if no more than {limits.plane_gap:g} mm "
            "of track lacks one and no split is crossed. "
            f"Crosstalk passes up to {limits.crosstalk:g}% of the neighbours' voltage, from the strongest two together, if "
            f"they switch as fast as a {limits.data_rate:g} Gb/s signal. Vias that change layer pass if the return current "
            f"has its own via or capacitor within {limits.return_via:g} mm and no more than {limits.stub:.2f} mm of via is unused.")
    if any(r.interface for r in routed):
        note += " A star marks a target that is assumed from the signal's name."
    if len(routed) < len(results):
        note += f" {len(results) - len(routed)} without track on every net are left out."
    return ("Signal checks", note,
            ["Signal", "Result", "Target (ohm)", "Impedance (ohm)", "Range (ohm)", "After factory (ohm)", "Length in tolerance",
             "Mismatch (ps)", "Plane breaks", "Crosstalk (%)", "Layer changes", "Via problems"],
            [[r.name, r.status, r.target_text + ("*" if r.interface else ""), _dash(r.impedance, 0),
              "-" if r.low is None else f"{r.low:.0f} to {r.high:.0f}",
              "-" if r.factory_low is None else f"{r.factory_low:.0f} to {r.factory_high:.0f}", share(r), _dash(r.skew, 2),
              "-" if r.plane_status == "not checked" else str(len(r.breaks)), _dash(r.crosstalk, 1),
              *(("-", "-") if r.via_status == "not checked" else (str(r.layer_changes), str(len(r.via_problems))))]
             for r in routed])


def _power_table(power):
    def millivolts(value):
        return "-" if value is None else f"{1000 * value:.1f}"

    return ("Voltage drop",
            "Voltage is at the worst pin, after the drop in copper and in beads or links, and less the rise of the "
            "ground pins. It assumes that each source and regulator gives exactly its stated voltage. A star marks "
            "a current that is an estimate.",
            ["Part", "Net", "Result", "Current (mA)", "Supply (V)", "At the pin (V)", "Minimum (V)",
             "Copper drop (mV)", "Bead and link drop (mV)", "Ground rise (mV)"],
            [[r.part, r.net, r.drop_status, "-" if r.amps is None else f"{1000 * r.amps:g}{'*' if r.estimate else ''}",
              _dash(r.supply, 2), _dash(r.volts, 3), _dash(r.minimum, 3), millivolts(r.copper_drop),
              millivolts(r.series_drop), millivolts(r.ground_rise)] for r in power])


def _capacitor_table(power):
    low, high = (f / 1e6 for f in BAND)
    return ("Capacitors",
            f"Impedance is the highest between {low:g} and {high:g} MHz from capacitors, planes, the regulator and what lies "
            f"behind beads. Ceramic capacitors count for {100 * KEPT:.0f}% of their marked value, and inductances and the "
            "regulator are typical ones, so read it as an estimate. The limit lets "
            f"{100 * STEP:.0f}% of the current switch at once for a {100 * RIPPLE:g}% change in voltage. "
            f"A capacitor must also be within {FAR:g} mm of every pin.",
            ["Part", "Net", "Result", "Capacitors", "Farthest pin (mm)", "Impedance (ohm)", "Limit (ohm)"],
            [[r.part, r.net, r.capacitor_status, ", ".join(r.capacitors) or "none", _dash(r.farthest_pin, 1),
              _dash(r.impedance, 2), _dash(r.target, 2)] for r in power])


def _current_table(currents):
    return ("Current in the copper",
            "The place in each net that is closest to its limit, by the IPC-2221 formula for how warm copper gets. Vias count "
            "as inner copper with 0.02 mm of plating. The formula is for long conductors, so it is careful about short "
            "narrow parts. Chips without a current are not counted.",
            ["Net", "Result", "Total (A)", "Busiest place", "Width or drill (mm)", "Current (A)", "Limit (A)"],
            [[c.net, c.status, f"{c.amps:.2f}", f"{c.worst.kind}{f' on {c.worst.layer}' if c.worst.layer else ''} at "
              f"({c.worst.shown[0]:.2f}, {c.worst.shown[1]:.2f})", f"{c.worst.width:.2f}", f"{c.worst.amps:.2f}",
              f"{c.worst.allowed:.2f}"] for c in currents if c.worst])


def _dash(value, digits):
    return "-" if value is None else f"{value:.{digits}f}"


def _changes(review):
    note = f"{review.unchanged} other problem{'s are' if review.unchanged != 1 else ' is'} the same as before."
    return (f"Changes since {review.older}", f"{note} {review.older_note}".strip(),
            ["Change", "Where", "Check", "Detail"], [list(c) for c in review.changes])


def _factory_table(layers):
    factory = layers.factory
    came = f" The layers are from {factory.source}, read on {READ_ON}." if factory.source else ""
    return (f"Built with {factory.name}", "Every check in this report uses these layers in place of the board's own. "
            f"They are listed under Stackup.{came} {factory.note} Ask the factory to confirm them before you order.".replace("  ", " "),
            ["Signal", "Target (ohm)", "Board's own layers (ohm)", "Result", "This factory (ohm)", "Result here"], layers.rows)


def report_tables(board, results, limits, power=(), review=None):
    """Every table of the report as (title, note, headings, rows)."""
    return list(_tables(board, results, limits, power, review or Review(find_problems(results, limits, power))))


def _tables(board, results, limits, power, review):
    """Yield (title, note, headings, rows) for each section."""
    if review.older:
        yield _changes(review)
    if review.layers:
        yield _factory_table(review.layers)
    yield _signal_table(results, limits)
    if power:
        yield _power_table(power)
        if getattr(power, "currents", None):
            yield _current_table(power.currents)
        yield _capacitor_table(power)
    place = f"Positions are X, Y in millimetres, as {board.program} shows them." if any(r.breaks or r.via_problems for r in results) or any(
        c.over for c in getattr(power, "currents", ())) else ""
    yield ("Problems", place,
           ["Where", "Problem"], [list(p) for p in _grouped(review.problems)])
    if review.accepted:
        yield ("Accepted", "These fail, but were accepted with a reason. One that gets worse comes back as a problem.",
               ["Where", "Check", "Now", "Reason"],
               [[p.where, p.check, p.amount, reason] for p, reason in review.accepted])
    grouped = {}
    power_notes = [(f"{r.part} on {r.net}", f"{kind}: {note}") for r in power
                   for kind, note, status in (("voltage drop", r.drop_note, r.drop_status),
                                              ("capacitors", r.capacitor_note, r.capacitor_status))
                   if note and status != "fail"]
    for entry in review.stale:
        grouped.setdefault("an accepted problem is gone, so it can be taken off the list", []).append(
            f"{entry['where']} ({entry['check'].lower()})")
    for name, note in [*_notes(results, limits), *power_notes]:
        grouped.setdefault(note, []).append(name)
    if grouped:
        yield "Notes", "", ["Where", "Note"], [[", ".join(v), k[0].upper() + k[1:] + "."] for k, v in grouped.items()]

    yield ("Stackup", f"These are the layers of {board.factory}, not the board's own." if board.factory else "", ["Layer", "Type", "Thickness (mm)", "Material", "Dielectric constant", "Loss tangent"], [
        [s.name, s.kind, _num(s.thickness, 3), s.material or "-",
         "-" if s.kind == "copper" else _num(s.epsilon_r),
         "-" if s.kind == "copper" else _num(s.loss_tangent, 3)]
        for s in board.stackup])

    bounds = board.bounds
    size = (bounds[2] - bounds[0]) * (bounds[3] - bounds[1]) if bounds else 0
    yield ("Ground copper", "Share of the board's bounding rectangle, so a shaped board never reaches 100%.",
           ["Layer", "Ground area (mm²)", "Share"],
           [[layer, _num(area, 0), f"{100 * area / size:.0f}%" if size else "-"]
            for layer, area in ground_area(board).items()])

    pairs = find_pairs(board)
    yield ("Differential pairs", LENGTH_NOTE,
           ["Pair", "Net class", "P (mm)", "N (mm)", "Difference (mm)", "Vias P/N", "Layers", "Widths (mm)"],
           [[p.name, p.net_class or "-", _routed(p.positive), _routed(p.negative),
             _num(p.mismatch, 3) if p.positive.length and p.negative.length else "-", f"{p.positive.vias}/{p.negative.vias}",
             ", ".join(c for c in board.copper_layers if c in p.positive.layers + p.negative.layers) or "-",
             ", ".join(f"{w:g}" for w in sorted({*p.positive.widths, *p.negative.widths})) or "-"]
            for p in pairs])

    yield ("Power rails", "Found from net names, backed by a capacitor to ground or a copper area. "
           "Voltages are read from the names.",
           ["Net", "Voltage", "Pads", "Capacitors to ground", "Copper areas (mm²)", "Thinnest track (mm)"],
           [[r.net, "not given" if r.voltage is None else f"{r.voltage:g} V", str(r.pads), str(len(r.capacitors)),
             ", ".join(f"{k} {v:.0f}" for k, v in r.area_by_layer.items()) or "-",
             "-" if r.min_width is None else f"{r.min_width:g}"]
            for r in find_rails(board)])


def _facts(board):
    bounds = board.bounds
    facts = [f"{len(board.copper_layers)} copper layers", f"{len(board.nets)} nets",
             f"{len({p.footprint for p in board.pads})} parts with pads",
             f"{len(board.tracks)} track pieces", f"{len(board.vias)} vias"]
    if bounds:
        facts.insert(0, f"{bounds[2] - bounds[0]:.1f} × {bounds[3] - bounds[1]:.1f} mm")
    return facts


def about(board, source):
    """What the board is, line by line."""
    return [f"{source}: {', '.join(_facts(board))}", *_warnings(board)]


def _warnings(board):
    yield from board.warnings
    if not board.stackup:
        yield "This board has no stackup, so impedance cannot be calculated from it."
    if board.unfilled_zones:
        yield (f"{board.unfilled_zones} copper areas are not filled. "
               "Fill them in KiCad (press B) and save, or they count as empty.")


def text_report(board, results, limits, power=(), review=None):
    review = review or Review(find_problems(results, limits, power))
    lines = [board.title, ", ".join(_facts(board))]
    lines += [f"Warning: {w}" for w in _warnings(board)]
    for title, note, headings, rows in _tables(board, results, limits, power, review):
        lines += ["", title.upper()]
        if not rows:
            lines.append("None found.")
            if review.older and title.startswith("Changes"):
                lines.append(note)
            continue
        if len(headings) == 2:
            lines += [f"{a}: {b}" for a, b in rows]
            if note:
                lines.append(note)
            continue
        widths = [max(len(r[i]) for r in [headings, *rows]) for i in range(len(headings))]
        for row in [headings, *rows]:
            lines.append("  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip())
        if note:
            lines.append(note)
    return "\n".join(lines)


def _curves(power):
    """A small chart for each supply pin group: impedance over frequency against the limit."""
    shown, seen = [], set()
    for r in power:
        if r.curve and r.target and (r.part, r.net) not in seen:
            seen.add((r.part, r.net))
            shown.append(_curve(r))
    if not shown:
        return ""
    return ("<h2>Supply impedance over frequency</h2><p>Lower is steadier. The dashed line is the limit, and only the shaded "
            f"band from {BAND[0] / 1e6:g} to {BAND[1] / 1e6:g} MHz decides the result. The regulator rules below it, and the "
            f'chip\'s own capacitors above.</p><div class="curves">{"".join(shown)}</div>')


def _short(value):
    return f"{float(f'{value:.2g}'):g}"


def _curve(r):
    width, height, left, bottom, top = 300, 170, 44, 22, 8
    values = [z for _, z in r.curve] + [r.target]
    low, high = math.floor(math.log10(min(values))), math.ceil(math.log10(max(values)))

    def x(hertz):
        return left + (width - left - 6) * math.log10(hertz / SPAN[0]) / math.log10(SPAN[1] / SPAN[0])

    def y(ohms):
        return top + (height - top - bottom) * (high - math.log10(ohms)) / (high - low)

    def ohm_text(power_of_ten):
        return f"{10.0 ** power_of_ten:g}" if power_of_ten >= 0 else f"{10.0 ** (power_of_ten + 3):g}m"

    step = max(1, math.ceil((high - low) / 5))
    grid = "".join(f'<path class="grid" d="M{left} {y(10.0 ** p):.1f}H{width - 6}"/><text x="{left - 5}" y="{y(10.0 ** p) + 4:.1f}" '
                   f'text-anchor="end">{ohm_text(p)}</text>' for p in range(low, high + 1, step))
    ticks = "".join(f'<text x="{x(f):.1f}" y="{height - 6}" text-anchor="{anchor}">{name}</text>' for f, name, anchor in (
        (1e4, "10 kHz", "start"), (1e6, "1 MHz", "middle"), (1e8, "100 MHz", "end")))
    line = "M" + "L".join(f"{x(f):.1f} {y(z):.1f}" for f, z in r.curve)
    points = r.curve[::4]
    hover = "".join(f'<rect class="hit" x="{x(f) - 3.2:.1f}" y="{top}" width="6.4" height="{height - top - bottom}"><title>'
                    f"{f / 1e6:.3g} MHz: {z:.3g} ohm</title></rect>" for f, z in points)
    name = escape(f"{r.part} on {r.net}")
    words = escape(f"Impedance of {r.part} on {r.net}: at most {_short(r.impedance)} ohm from 1 to 20 MHz, limit {_short(r.target)} ohm")
    return (f'<figure><figcaption>{name}<small>highest in the band {_short(r.impedance)} ohm, limit {_short(r.target)} ohm</small></figcaption>'
            f'<svg role="img" aria-label="{words}" viewBox="0 0 {width} {height}">'
            f'<rect class="band" x="{x(BAND[0]):.1f}" y="{top}" width="{x(BAND[1]) - x(BAND[0]):.1f}" height="{height - top - bottom}"/>'
            f'{grid}{ticks}<path class="limit" d="M{left} {y(r.target):.1f}H{width - 6}"/><path class="line" d="{line}"/>{hover}</svg></figure>')


def _drawing(board, results, power=()):
    bounds = board.bounds
    if bounds is None:
        return ""
    status = {net: r.status for r in results for net in r.nets}

    def path(points):
        return "M" + "L".join(f"{x:.3f} {y:.3f}" for x, y in points)

    plain, bright = [], []
    for t in board.tracks:
        line = path(arc_points(t.start, t.mid, t.end) if t.mid else [t.start, t.end])
        if t.net in status:
            kind = {"pass": "pass", "accepted": "pass", "fail": "fail"}.get(status[t.net], "open")
            bright.append(f'<path class="{kind}" stroke-width="{t.width:g}" d="{line}">'
                          f"<title>{escape(t.net)} on {escape(t.layer)}: {status[t.net]}</title></path>")
        else:
            plain.append(f'<path class="track" stroke-width="{t.width:g}" d="{line}"/>')
    marks = "".join(f'<circle class="mark" cx="{b.at[0]:.3f}" cy="{b.at[1]:.3f}" r="0.8">'
                    f"<title>{escape(b.text)}</title></circle>" for r in results for b in [*r.breaks, *r.via_problems])
    marks += "".join(f'<circle class="mark" cx="{s.at[0]:.3f}" cy="{s.at[1]:.3f}" r="0.8"><title>{escape(s.text)}</title></circle>'
                     for c in getattr(power, "currents", ()) for s in c.over)
    outline = "".join(f'<path class="edge" d="{path(p)}"/>' for p in board.outline)
    x0, y0, x1, y1 = bounds
    return (f'<svg role="img" aria-label="Board tracks, with checked signals highlighted" '
            f'viewBox="{x0 - 1:g} {y0 - 1:g} {x1 - x0 + 2:g} {y1 - y0 + 2:g}">'
            f'{outline}{"".join(plain)}{"".join(bright)}{marks}</svg>'
            '<p>All copper layers, seen from the top. Checked signals: <b class="fail">red fails</b>, '
            '<b class="pass">blue passes or was accepted</b>, <b class="open">purple could not be fully checked</b>. '
            "Circles mark plane breaks, via problems and copper with too much current.<span class=screen> Hover over a track to see its net.</span></p>")


_STYLE = """
:root{color-scheme:light dark;--text:#1c2321;--soft:#5b6663;--line:#d5dcd9;--page:#fbfcfb;--track:#a9b8b2;--fail:#c62828;--pass:#1769c2;--open:#8142b8}
@media(prefers-color-scheme:dark){:root{--text:#e6ebe9;--soft:#9aa7a3;--line:#33403c;--page:#121816;--track:#465750;--fail:#ff7b72;--pass:#6cb2ff;--open:#c99bf2}}
body{font:16px/1.5 system-ui,sans-serif;color:var(--text);background:var(--page);max-width:1000px;margin:auto;padding:24px 16px}
h1{margin:0;line-height:1.2}h2{margin:36px 0 8px}p{color:var(--soft);margin:6px 0}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:6px 14px 6px 0;border-bottom:1px solid var(--line);white-space:nowrap}
svg{display:block;width:100%;max-height:75vh;margin-top:20px}path{fill:none;stroke-linecap:round;stroke-linejoin:round}
.edge{stroke:var(--text);stroke-width:.2}.track{stroke:var(--track)}path.fail,.mark{stroke:var(--fail)}path.pass{stroke:var(--pass)}path.open{stroke:var(--open)}
b.fail,td.fail{color:var(--fail)}b.pass{color:var(--pass)}b.open{color:var(--open)}td.fail{font-weight:600}
.mark{fill:none;stroke-width:.25}td.words{white-space:normal;min-width:260px}
.curves{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:18px 24px}figure{margin:0}
figcaption{font-size:14px;font-weight:600;overflow-wrap:anywhere}figcaption small{display:block;font-weight:400;color:var(--soft)}
.curves svg{margin-top:4px;max-height:none}.curves text{fill:var(--soft);font-size:11px}
.grid{stroke:var(--line);stroke-width:1}.band{fill:var(--line);opacity:.35}.line{stroke:var(--pass);stroke-width:2}
.limit{stroke:var(--text);stroke-width:1.5;stroke-dasharray:5 4}.hit{fill:transparent}
.warn{color:var(--fail);font-weight:600}
@page{size:A4 landscape;margin:12mm}
@media print{:root{color-scheme:light;--text:#1c2321;--soft:#4b5653;--line:#d5dcd9;--page:#fff;--track:#a9b8b2;--fail:#c62828;--pass:#1769c2;--open:#8142b8}
body{max-width:none;padding:0;font-size:12px}table{font-size:9.5px}th,td{padding:3px 8px 3px 0;white-space:normal;overflow-wrap:anywhere}th{vertical-align:bottom}
td{print-color-adjust:exact}.wrap{overflow:visible}thead{display:table-header-group}tr,figure,svg{break-inside:avoid}h2,h2+p:has(+.curves){break-after:avoid}h2{margin-top:22px}.screen{display:none}
svg{max-height:150mm}.curves{grid-template-columns:repeat(3,1fr)}}
"""


def html_report(board, source, results, limits, power=(), review=None):
    review = review or Review(find_problems(results, limits, power))
    parts = [f"<h1>{escape(board.title)}</h1>", f"<p>{escape(source)}: {escape(', '.join(_facts(board)))}</p>"]
    parts += [f'<p class="warn">{escape(w)}</p>' for w in _warnings(board)]
    parts.append(_drawing(board, results, power))
    for title, note, headings, rows in _tables(board, results, limits, power, review):
        parts.append(f"<h2>{escape(title)}</h2>")
        if not rows:
            parts.append("<p>None found.</p>")
            if review.older and title.startswith("Changes"):
                parts.append(f"<p>{escape(note)}</p>")
            continue
        head = "".join(f'<th scope="col">{escape(h)}</th>' for h in headings)
        words = ' class="words"' if len(headings) == 2 else ""
        body = "".join("<tr>" + "".join(
            f'<td{words or (" class=fail" if c == "fail" else "")}>{escape(c)}</td>' for c in r) + "</tr>" for r in rows)
        parts.append(f'<div class="wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
        if note:
            parts.append(f"<p>{escape(note)}</p>")
        if title == "Capacitors":
            parts.append(_curves(power))
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{escape(board.title)}</title><style>{_STYLE}</style></head><body>"
            + "\n".join(parts) + "</body></html>\n")
