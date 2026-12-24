"""What fails, what was accepted with a reason, and what changed since an older version."""

import copy
import json
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .decoupling import FAR
from .factories import FactoryChange
from .power import PowerFileError, PowerResults, check_power, read_setup
from .signal import check_signals

GROWN = 0.05  # an accepted problem comes back when it is this much worse, as a share
SAME = 0.02  # a smaller change than this, as a share, is no news
SIGNAL_CHECKS = {"Impedance": "impedance_status", "Length mismatch": "skew_status", "Return plane": "plane_status",
                 "Crosstalk": "crosstalk_status", "Vias": "via_status"}
POWER_CHECKS = {"Voltage drop": "drop_status", "Capacitors": "capacitor_status"}
COPPER_CHECKS = {"Copper current": "current_status"}
CHECKS = {**SIGNAL_CHECKS, **POWER_CHECKS, **COPPER_CHECKS}


class AcceptedFileError(ValueError):
    """The file of accepted problems cannot be used."""


@dataclass
class Problem:
    where: str  # signal, or part and net
    check: str
    size: float  # how bad it is, only comparable within the same check
    amount: str  # the size in words
    texts: List[str]
    at: List[Tuple[float, float]] = field(default_factory=list)  # where each text applies, if it has a place


@dataclass
class Review:
    problems: List[Problem]  # still open
    accepted: List[Tuple[Problem, str]] = field(default_factory=list)  # with the reason
    stale: List[dict] = field(default_factory=list)  # accepted, but no longer a problem
    older: str = ""  # name of the version compared with
    changes: List[Tuple[str, str, str, str]] = field(default_factory=list)  # change, where, check, detail
    unchanged: int = 0
    older_note: str = ""
    layers: Optional[FactoryChange] = None  # set when a factory's layers are used


def find_problems(results, limits, power=()):
    """Every failed check, one entry for each signal or part."""
    return [p for r in results for p in _signal_problems(r, limits)] + [p for r in power for p in _power_problems(r)] + [
        Problem(c.net, "Copper current", c.worst.amps / c.worst.allowed, f"{c.worst.amps:.2f} A in the busiest {c.worst.kind}",
                [f"{spot.text}." for spot in c.over], [spot.at for spot in c.over]) for c in getattr(power, "currents", ()) if c.current_status == "fail"]


def _signal_problems(r, limits):
    if r.impedance_status == "fail":
        shape = f"{r.width:g} mm wide" + (f", {r.gap:g} mm apart" if r.gap else "")
        off = r.target - r.impedance if r.impedance < r.target else r.impedance - (r.target_high or r.target)
        yield Problem(r.name, "Impedance", off, f"{r.impedance:.0f} ohm", [
            f"Typical impedance is {r.impedance:.0f} ohm. The target is {r.target_text} ohm"
            f"{f', typical for {r.interface}' if r.interface else ''}, plus or minus {limits.tolerance:g}%. "
            f"The track there is {shape}.{_ways(r)}"])
    if r.skew_status == "fail":
        time = "" if r.skew is None else f", or {r.skew:.1f} ps"
        limit = f"{limits.skew:g} ps" if r.length_limit is None else f"{r.length_limit:g} mm, from the board's own rules"
        yield Problem(r.name, "Length mismatch", r.mismatch, f"{r.mismatch:.2f} mm", [
            f"The two sides differ by {r.mismatch:.2f} mm{time}. The limit is {limit}. Lengthen {r.shorter} to match."])
    if r.breaks:
        length = sum(b.length for b in r.breaks)
        yield Problem(r.name, "Return plane", length, f"{_places(len(r.breaks))}, {length:.2f} mm",
                      [f"{b.text[0].upper()}{b.text[1:]}." for b in r.breaks], [b.at for b in r.breaks])
    if r.crosstalk_status == "fail":
        beside = " and ".join(f"{name} ({length:.1f} mm alongside)" for name, length in r.crosstalk_from)
        yield Problem(r.name, "Crosstalk", r.crosstalk, f"{r.crosstalk:.1f}%", [
            f"Crosstalk can reach {r.crosstalk:.1f}% of the neighbours' voltage, from {beside}. The limit is "
            f"{limits.crosstalk:g}%. {_more_space(r)}"])
    if r.via_problems:
        yield Problem(r.name, "Vias", len(r.via_problems), _places(len(r.via_problems)), [f"{v.text}." for v in r.via_problems],
                      [v.at for v in r.via_problems])


def _power_problems(r):
    where = f"{r.part} on {r.net}"
    if r.drop_status == "fail":
        if r.volts is None:
            yield Problem(where, "Voltage drop", 1e6, "no supply", [f"{r.drop_note[0].upper()}{r.drop_note[1:]}."])
        else:
            yield Problem(where, "Voltage drop", r.minimum - r.volts, f"{r.volts:.3f} V", [
                f"The worst pin gets {r.volts:.3f} V. It needs at least {r.minimum:.3f} V."])
    if r.capacitor_status == "fail":
        if not r.capacitors:
            yield Problem(where, "Capacitors", 1e6, "none", ["No capacitor joins this net to ground."])
            return
        texts, sizes, amounts = [], [], []
        if r.farthest_pin > FAR:
            sizes.append(r.farthest_pin / FAR)
            amounts.append(f"{r.farthest_pin:.1f} mm")
            texts.append(f"The nearest capacitor to one pin is {r.farthest_pin:.1f} mm away. The limit is {FAR:g} mm.")
        if r.target is not None and r.impedance > r.target:
            sizes.append(r.impedance / r.target)
            amounts.append(f"{r.impedance:.2f} ohm")
            texts.append(f"The supply reaches {r.impedance:.2f} ohm at {r.worst_hertz / 1e6:.0f} MHz. The limit for this current is {r.target:.2f} ohm.")
        yield Problem(where, "Capacitors", max(sizes), ", ".join(amounts), texts)


def _places(count):
    return f"{count} place{'s' if count != 1 else ''}"


def _ways(r):
    """Changes that would reach the target impedance, layer by layer."""
    ways = {}
    for fix in r.fixes:
        ways.setdefault(fix.layer, []).append(fix)
    return "".join(f" To reach about {sum(f.impedance for f in fixes) / len(fixes):.0f} ohm on {layer}, use "
                   f"{', or '.join(f.text for f in fixes)}." for layer, fixes in ways.items())


def _more_space(r):
    if r.clear_space is None:
        return "More space between them or a shorter run side by side lowers it."
    return (f"Keeping {r.clear_space:g} mm clear beside this signal would meet it. "
            "So can a shorter run side by side.")


def accepted_file(board_path):
    return board_path.with_suffix(".accepted.json")


def read_accepted(path):
    """The accepted problems as {"where", "check", "size", "reason"}; none if there is no file."""
    if not path.exists():
        return []
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["accepted"]
        for e in entries:
            float(e["size"]), e["reason"].strip, e["where"].strip
            if e["check"] not in CHECKS:
                raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise AcceptedFileError(f"{path.name} is not a readable list of accepted problems") from error
    return entries


def accept(path, problem, reason):
    """Add a problem to the file, or replace its reason. A reason of None takes it out."""
    entries = [e for e in read_accepted(path) if (e["where"], e["check"]) != (problem.where, problem.check)]
    if reason is not None:
        entries.append({"where": problem.where, "check": problem.check, "size": round(problem.size, 6), "reason": reason})
    part = path.with_name(path.name + ".part")  # a failure must not leave half a file
    part.write_text(json.dumps({"accepted": entries}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    part.replace(path)


def review(results, limits, power=(), accepted=()):
    """(results, power, Review) with the accepted problems taken out of what fails.

    The results given are left as they are.
    """
    results = [copy.copy(r) for r in results]
    power = PowerResults(map(copy.copy, power), map(copy.copy, getattr(power, "currents", ())))
    reasons = {(e["where"], e["check"]): e for e in accepted}
    found = Review([])
    owners = {**{(r.name, c): r for r in results for c in SIGNAL_CHECKS},
              **{(f"{r.part} on {r.net}", c): r for r in power for c in POWER_CHECKS},
              **{(r.net, c): r for r in power.currents for c in COPPER_CHECKS}}
    for problem in find_problems(results, limits, power):
        entry = reasons.pop((problem.where, problem.check), None)
        if entry and problem.size <= entry["size"] * (1 + GROWN) + 1e-6:
            found.accepted.append((problem, entry["reason"]))
            setattr(owners[problem.where, problem.check], CHECKS[problem.check], "accepted")
            continue
        if entry:
            problem.texts.append(f"This was accepted ({entry['reason']}), but it is worse now.")
        found.problems.append(problem)
    states = _states(results, power)
    found.stale = [e for key, e in reasons.items() if states.get(key) == "pass"]
    return results, power, found


def _states(results, power):
    """The status of each check by (where, check)."""
    found = {(r.name, check): getattr(r, name) if r.routed else "not checked"
             for r in results for check, name in SIGNAL_CHECKS.items()}
    found.update({(f"{r.part} on {r.net}", check): getattr(r, name) for r in power for check, name in POWER_CHECKS.items()})
    found.update({(r.net, check): getattr(r, name) for r in getattr(power, "currents", ()) for check, name in COPPER_CHECKS.items()})
    return found


def compare(older, newer, limits):
    """(changes, how many problems stayed the same) between two (results, power) pairs."""
    before, now = _states(*older), _states(*newer)
    old = {(p.where, p.check): p for p in find_problems(older[0], limits, older[1])}
    new = {(p.where, p.check): p for p in find_problems(newer[0], limits, newer[1])}
    changes, unchanged = [], 0
    for key, problem in new.items():
        if key not in old:
            why = {"pass": "it passed before"}.get(before.get(key), "it was not checked before" if key in before
                                                   else "it was not on the older board")
            changes.append(("New", *key, f"{problem.amount}; {why}"))
            continue
        change = problem.size - old[key].size
        if abs(change) <= SAME * max(old[key].size, 1e-9):
            unchanged += 1
        else:
            changes.append(("Worse" if change > 0 else "Better, still fails", *key, f"{old[key].amount} before, {problem.amount} now"))
    for key, problem in old.items():
        if key in new:
            continue
        if now.get(key) == "pass":
            changes.append(("Fixed", *key, f"{problem.amount} before"))
        elif key in now:
            changes.append(("Not checked now", *key, f"{problem.amount} before, so look at why it is not checked"))
        else:
            changes.append(("No longer there", *key, f"{problem.amount} before; the signal or part is not on this board"))
    order = ["New", "Worse", "Not checked now", "Better, still fails", "Fixed", "No longer there"]
    return sorted(changes, key=lambda c: order.index(c[0])), unchanged


def check_older(board, limits, targets, power_files):
    """((results, power), note) for an older version, with the first power file that fits it."""
    results, note = check_signals(board, limits, targets), ""
    for file in power_files:
        if file.exists():
            try:
                return (results, check_power(board, read_setup(file, board))), ""
            except PowerFileError as error:
                note = f"Power was not compared, because the currents do not fit the older board: {error}."
    return (results, []), note
