"""Power checks: voltage drop and decoupling capacitors.

A board file does not say what each chip draws, so these checks read a small
JSON file beside the board. template() writes one to fill in.
"""

import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np

from .analysis import find_rails, is_ground
from .dcsolver import Network, layer_depths

MAX_DROP = 0.03  # share of the supply voltage, when no minimum is given
RIPPLE = 0.05  # allowed share of the supply voltage
STEP = 0.5  # share of the current that can switch suddenly
BAND = (1e6, 20e6)  # Hz; regulators work below this and chips' own capacitors above
FAR = 5.0  # mm from a supply pin to its nearest capacitor
KEPT = 0.7  # share of a ceramic capacitor's marked value left in use
ESR = 0.01  # ohm
# Typical inductance of the capacitor itself, in nH, by imperial package size.
ESL = {"0201": 0.3, "0402": 0.45, "0603": 0.6, "0805": 0.75, "1206": 1.0, "1210": 1.0}
TRACK_NH = 0.6  # nH per mm between a capacitor and the pin
_PASSIVE = re.compile(r"(?:R|C|L|FB|D|TP|J|P|X|H|SP|SW|N|F|JP|SJ|MH|FID)\d")
_SERIES = re.compile(r"(?:R|L|FB|F|JP|SJ)\d")
_PREFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0, "r": 1.0, "k": 1e3, "M": 1e6}


class PowerFileError(ValueError):
    """The power file has a mistake that the user can fix."""


@dataclass
class PowerSetup:
    sources: List[dict] = field(default_factory=list)  # part, net, volts
    regulators: List[dict] = field(default_factory=list)  # part, input, output, volts, efficiency
    series: List[dict] = field(default_factory=list)  # part, ohms
    loads: List[dict] = field(default_factory=list)  # part, net, amps, min_volts, estimate, note
    copper_celsius: float = 40.0


@dataclass
class LoadResult:
    part: str
    net: str
    amps: Optional[float]
    estimate: bool
    supply: Optional[float] = None  # volts before any drop
    volts: Optional[float] = None  # at the worst pin, with its ground rise taken off
    minimum: Optional[float] = None
    copper_drop: Optional[float] = None
    series_drop: Optional[float] = None  # lost in beads and resistors
    ground_rise: Optional[float] = None
    drop_status: str = "not checked"
    drop_note: str = ""
    capacitors: List[str] = field(default_factory=list)
    farthest_pin: Optional[float] = None  # mm to its nearest capacitor
    impedance: Optional[float] = None  # ohms, worst in the band
    target: Optional[float] = None
    capacitor_status: str = "not checked"
    capacitor_note: str = ""

    @property
    def status(self):
        found = {self.drop_status, self.capacitor_status}
        if "fail" in found:
            return "fail"
        if "accepted" in found:
            return "accepted"
        return found.pop() if len(found) == 1 else "part checked"


def quantity(text):
    """The first electrical value in a part's value text: "4u7" is 4.7e-6."""
    for word in re.split(r"[\s_/,;]+", text):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([pnuµmkMR]?)(\d*)(?:F|H|R|Ohms?|Ω)?", word)
        if m and (m[2] or m[0][-1] in "FHΩms"):
            number = float(f"{m[1]}.{m[3]}") if m[3] else float(m[1])
            return number * _PREFIX[m[2] if m[2] != "R" else "r"]
    return None


def read_setup(path, board):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        known = PowerSetup.__dataclass_fields__
        extra = set(data) - set(known) - {"about"}
        if extra:
            raise PowerFileError(f"{path.name}: unknown entry {', '.join(sorted(extra))}")
        setup = PowerSetup(**{k: v for k, v in data.items() if k in known})
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as error:
        raise PowerFileError(f"{path.name} is not readable: {error}") from error
    pads = {(p.footprint, p.net) for p in board.pads}
    parts = {p.footprint for p in board.pads}

    def need(entry, kind, *keys):
        missing = [k for k in keys if entry.get(k) is None]
        if missing:
            raise PowerFileError(f"{path.name}: {entry.get('part', 'an entry')} in {kind} needs {' and '.join(missing)}")

    for s in setup.sources:
        need(s, "sources", "part", "net", "volts")
    for r in setup.regulators:
        need(r, "regulators", "part", "input", "output", "volts")
    for s in setup.series:
        need(s, "series", "part", "ohms")
        if s["part"] not in parts:
            raise PowerFileError(f"{path.name}: {s['part']} is not on the board")
    for item in setup.loads:
        need(item, "loads", "part", "net")
    pairs = [(e["part"], e["net"]) for e in setup.sources + setup.loads]
    pairs += [(r["part"], r[k]) for r in setup.regulators for k in ("input", "output")]
    for part, net in pairs:
        if (part, net) not in pads:
            raise PowerFileError(f"{path.name}: {part} has no pad on {net}")
    return setup


def template(board):
    """A power file with everything the board tells, and null where it does not."""
    values = {p.reference: p.value for p in board.parts}
    by_part = defaultdict(list)
    for pad in board.pads:
        if pad.net:
            by_part[pad.footprint].append(pad)
    grounded = {n for part, pads in by_part.items() if re.match(r"C\d", part)
                for n in {p.net for p in pads} if any(is_ground(p.net) for p in pads) and not is_ground(n)}
    volts = {r.net: r.voltage for r in find_rails(board)}

    # Rails also continue through beads, inductors and 0 ohm links.
    links = {}
    for part, pads in by_part.items():
        nets = sorted({p.net for p in pads})
        ohms = quantity(values.get(part, "")) if part[0] == "R" else None
        if _SERIES.match(part) and len(nets) == 2 and not any(map(is_ground, nets)) \
                and (part[0] != "R" or (ohms is not None and ohms < 1)):
            links[part] = nets
    grew = True
    while grew:
        grew = False
        for a, b in list(links.values()) + [n[::-1] for n in links.values()]:
            if a in volts and (b not in volts and b in grounded or b in volts and volts[b] is None and volts[a]):
                volts[b], grew = volts[a], True

    setup = PowerSetup()
    regulators = {}
    for part, pads in sorted(by_part.items()):
        output = {p.net for p in pads if re.fullmatch(r"V?OUT\d*|VO", p.function, re.I) and p.net in volts}
        entry = {p.net for p in pads if re.fullmatch(r"P?V?IN\d*|VI", p.function, re.I) and p.net in volts}
        if len(output) == 1 and len(entry) == 1 and output != entry:
            regulators[part] = True
            net = output.pop()
            setup.regulators.append({"part": part, "input": entry.pop(), "output": net, "volts": volts[net]})
    made = {r["output"] for r in setup.regulators}
    for part, pads in sorted(by_part.items()):
        nets = sorted({p.net for p in pads if p.net in volts})
        if re.match(r"(?:J|P|X)\d", part):
            setup.sources += [{"part": part, "net": n, "volts": volts[n]} for n in nets if n not in made]
        elif part and not _PASSIVE.match(part) and part not in regulators:
            setup.loads += [{"part": part, "net": n, "amps": None, "min_volts": None, "estimate": False,
                             "note": ", ".join(sorted({p.function for p in pads if p.net == n and p.function}))}
                            for n in nets]
    setup.series = [{"part": part, "ohms": 0.02 if part[0] == "R" else None}
                    for part, nets in sorted(links.items()) if all(n in volts for n in nets)]
    about = ("Fill in what the board file cannot say. sources: keep only the parts that bring power in. loads: amps is "
             "the most each part draws from that net; min_volts comes from its datasheet; set estimate to true for a "
             "guess. series: resistance of beads and links. Remove lines that do not apply.")
    return json.dumps({"about": about, **setup.__dict__}, indent=1, ensure_ascii=False)


def check_power(board, setup):
    heights = layer_depths(board)
    results = [LoadResult(item["part"], item["net"], item.get("amps"), bool(item.get("estimate")),
                          minimum=item.get("min_volts")) for item in setup.loads]
    _voltage_drop(board, setup, results)
    for r in results:
        _capacitors(board, r, heights)
    return results


def _voltage_drop(board, setup, results):
    pads = defaultdict(list)
    for p in board.pads:
        pads[p.footprint, p.net].append(p)
    nets_of = defaultdict(set)
    for p in board.pads:
        if p.net:
            nets_of[p.footprint].add(p.net)

    # Each domain is a supply with every net that beads and links join to it.
    links = [(s, *sorted(nets_of[s["part"]])) for s in setup.series if len(nets_of[s["part"]]) == 2]
    supplies = [dict(s, net=s["net"]) for s in setup.sources]
    supplies += [{"part": r["part"], "net": r["output"], "volts": r["volts"], "regulator": r} for r in setup.regulators]
    domain = {}
    for index, s in enumerate(supplies):
        if s["net"] in domain:
            first = supplies[domain[s["net"]]]
            if first["volts"] != s["volts"]:
                raise PowerFileError(f"{s['net']} has two supplies with different voltages, "
                                     f"{first['part']} and {s['part']}")
            first.setdefault("also", []).append(s["part"])
            continue
        domain[s["net"]] = index
        todo = [s["net"]]
        while todo:
            net = todo.pop()
            for _, a, b in links:
                for here, there in ((a, b), (b, a)):
                    if here == net and there not in domain:
                        domain[there] = index
                        todo.append(there)

    amps = defaultdict(float)  # by domain, including the regulators it feeds
    drawn = defaultdict(list)  # by domain: part, net, amps
    returned = defaultdict(float)  # ground current by part; negative where it leaves
    for r in results:
        if r.net in domain and r.amps:
            drawn[domain[r.net]].append((r.part, r.net, r.amps))
            returned[r.part] += r.amps
    waiting = [i for i, s in enumerate(supplies) if i in domain.values()]
    while waiting:
        # A supply is ready once every regulator it feeds has been added up.
        ready = [i for i in waiting if not any(
            j in waiting and j != i and supplies[j].get("regulator", {}).get("input") in domain
            and domain[supplies[j]["regulator"]["input"]] == i for j in waiting)]
        if not ready:
            raise PowerFileError("the regulators feed each other in a loop")
        for i in ready:
            waiting.remove(i)
            amps[i] = sum(a for *_, a in drawn[i])
            s = supplies[i]
            sharing = [s["part"], *s.get("also", [])]
            for part in sharing:
                returned[part] -= amps[i] / len(sharing)
            reg = s.get("regulator")
            if reg and reg["input"] in domain:
                feed = supplies[domain[reg["input"]]]
                taken = amps[i]
                if reg.get("efficiency"):
                    taken *= reg["volts"] / (feed["volts"] * reg["efficiency"])
                drawn[domain[reg["input"]]].append((reg["part"], reg["input"], taken))
                returned[reg["part"]] += taken

    rises, ground_note = _ground_rise(board, setup, returned)
    solved = {}
    for i, s in enumerate(supplies):
        members = [n for n, d in domain.items() if d == i]
        if not members:
            continue
        network = Network(board, celsius=setup.copper_celsius)
        for net in members:
            network.add_net(net)
        joints = []
        for link, a, b in links:
            if a in members and b in members:
                ends = []
                for net in (a, b):
                    nodes = [network.pad_node[id(p)] for p in pads[link["part"], net]]
                    network.joined += [(nodes[0], n) for n in nodes[1:]]
                    ends.append(nodes[0])
                network.add_resistor(*ends, link["ohms"])
                joints.append((a, b, ends))
        held = {network.pad_node[id(p)]: s["volts"] for part in [s["part"], *s.get("also", [])]
                for p in pads[part, s["net"]]}
        currents = defaultdict(float)
        for part, net, a in drawn[i]:
            for p in pads[part, net]:
                currents[network.pad_node[id(p)]] += a / len(pads[part, net])
        volts = network.solve(held, currents)
        # Voltage lost in series parts on the way to each net.
        lost, todo = {s["net"]: 0.0}, [s["net"]]
        while todo:
            net = todo.pop()
            for a, b, (na, nb) in joints:
                for here, there in ((a, b), (b, a)):
                    if here == net and there not in lost:
                        lost[there] = lost[net] + abs(float(volts[na] - volts[nb]))
                        todo.append(there)
        solved[i] = network, volts, lost

    for r in results:
        if r.amps is None:
            r.drop_note = "its current is not given"
            continue
        if r.net not in domain:
            r.drop_note = "no source or regulator feeds it in the power file"
            continue
        i = domain[r.net]
        network, volts, lost = solved[i]
        r.supply = supplies[i]["volts"]
        worst = min(float(volts[network.pad_node[id(p)]]) for p in pads[r.part, r.net])
        if any(math.isnan(volts[network.pad_node[id(p)]]) for p in pads[r.part, r.net]):
            r.drop_note = "no copper joins every pin to the supply"
            r.drop_status = "fail"
            continue
        reference = supplies[i]["part"] if supplies[i].get("regulator") else None
        rise = rises.get(r.part)
        if rise is not None and reference:
            rise -= rises.get(reference, 0.0)  # a regulator holds its output against its own ground pin
        r.ground_rise = rise
        r.series_drop = lost[r.net]
        r.copper_drop = r.supply - worst - r.series_drop
        r.volts = worst - (rise or 0.0)
        if r.minimum is None:
            r.minimum = r.supply * (1 - MAX_DROP)
        r.drop_status = "pass" if r.volts >= r.minimum else "fail"
        if rise is None:
            r.drop_note = ground_note or "its ground connection was not found, so ground rise is left out"


def _ground_rise(board, setup, returned):
    """Volts at each part's worst ground pin, against the main supply's."""
    count = defaultdict(int)
    for p in board.pads:
        if is_ground(p.net):
            count[p.net] += 1
    entry = {s["part"] for s in setup.sources}
    if not count or not entry:
        return {}, "ground rise is left out because no source or ground net was found"
    ground = max(count, key=count.get)
    pads = defaultdict(list)
    for p in board.pads:
        if p.net == ground:
            pads[p.footprint].append(p)
    network = Network(board, celsius=setup.copper_celsius)
    network.add_net(ground)
    held = {network.pad_node[id(p)]: 0.0 for part in entry for p in pads[part]}
    if not held:
        return {}, "ground rise is left out because the source has no ground pin"
    currents = defaultdict(float)
    for part, a in returned.items():
        if part not in entry:
            for p in pads[part]:
                currents[network.pad_node[id(p)]] -= a / len(pads[part])
    volts = network.solve(held, currents)
    rises = {}
    for part in returned:
        values = [float(volts[network.pad_node[id(p)]]) for p in pads[part]]
        if values and not any(map(math.isnan, values)):
            rises[part] = max(values)
    return rises, ""


def _capacitors(board, r, heights):
    pins = [p for p in board.pads if p.footprint == r.part and p.net == r.net]
    parts = {p.reference: p for p in board.parts}
    by_part = defaultdict(list)
    for p in board.pads:
        by_part[p.footprint].append(p)
    found, unknown = [], []
    for part, pads in by_part.items():
        if re.match(r"C\d", part) and any(p.net == r.net for p in pads) and any(is_ground(p.net) for p in pads):
            farads = quantity(parts[part].value)
            if not farads:
                unknown.append(part)
                continue
            found.append((part, farads, next(p for p in pads if p.net == r.net)))
    r.capacitors = [c[0] for c in found]
    if unknown:
        r.capacitor_note = f"the value of {', '.join(unknown)} could not be read"
    if not found:
        r.capacitor_note = r.capacitor_note or "no capacitor to ground on this net"
        if not unknown:
            r.capacitor_status = "fail"
        return
    r.farthest_pin = max(min(math.dist(p.at, c.at) for _, _, c in found) for p in pins)

    outer = board.copper_layers[0], board.copper_layers[-1]
    frequency = np.geomspace(*BAND, 60)
    w = 2 * math.pi * frequency
    admittance = 0
    for part, farads, pad in found:
        size = next((s for s in ESL if s in parts[part].package), "0402")
        layers = board.copper_layers
        side = pad.layers[0]
        beside = layers[1] if side == outer[0] and len(layers) > 1 else layers[-2] if len(layers) > 1 else side
        depth = abs(heights[side] - heights[beside])
        near = min(math.dist(p.at, pad.at) for p in pins)
        # The part, two vias down to the plane, and the way to the pin.
        henries = (ESL[size] + 0.8 * depth + TRACK_NH * near) * 1e-9
        admittance = admittance + 1 / (ESR + 1j * (w * henries - 1 / (w * farads * KEPT)))
    r.impedance = float(np.abs(1 / admittance).max())
    if not r.amps or not r.supply:
        r.capacitor_note = r.capacitor_note or "no target without the current and the supply voltage"
        return
    r.target = RIPPLE * r.supply / (STEP * r.amps)
    r.capacitor_status = "pass" if r.impedance <= r.target and r.farthest_pin <= FAR else "fail"
