"""Compare the field solver with exact and published results."""

import math

import pytest
from scipy.special import ellipk

from sipi.fieldsolver import CrossSection, solve

THIN = 1e-4


def stripline(w, b, er):
    """Exact for a zero-thickness strip midway between planes."""
    k = 1 / math.cosh(math.pi * w / (2 * b))
    return 30 * math.pi / math.sqrt(er) * ellipk(k**2) / ellipk(1 - k**2)


def coupled_stripline_odd(w, s, b, er):
    """Exact odd-mode result (Cohn, 1955)."""
    k = math.tanh(math.pi * w / (2 * b)) / math.tanh(math.pi * (w + s) / (2 * b))
    return 30 * math.pi / math.sqrt(er) * ellipk(1 - k**2) / ellipk(k**2)


def microstrip(w, h, er):
    """Hammerstad and Jensen, 1980. Zero thickness, stated error below 0.2%."""
    u = w / h
    a = 1 + math.log((u**4 + (u / 52) ** 2) / (u**4 + 0.432)) / 49 + math.log(1 + (u / 18.1) ** 3) / 18.7
    b = 0.564 * ((er - 0.9) / (er + 3)) ** 0.053
    effective = (er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u) ** (-a * b)
    f = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    z = 376.730 / (2 * math.pi) * math.log(f / u + math.sqrt(1 + (2 / u) ** 2))
    return z / math.sqrt(effective), effective


@pytest.mark.parametrize("w, h, er", [(0.1, 0.25, 4.2), (0.2, 0.1, 4.2), (1.0, 0.5, 3.5)])
def test_microstrip(w, h, er):
    line = solve(CrossSection(width=w, thickness=THIN, below=((h, er),)))
    z, effective = microstrip(w, h, er)
    assert line.impedance == pytest.approx(z, rel=0.012)
    assert line.effective_er == pytest.approx(effective, rel=0.012)


@pytest.mark.parametrize("w, b", [(0.1, 0.4), (0.3, 0.4)])
def test_stripline(w, b):
    half = ((b / 2, 4.0),)
    line = solve(CrossSection(width=w, thickness=THIN, below=half, above=half, plane_above=True, fill_er=4.0))
    assert line.impedance == pytest.approx(stripline(w, b, 4.0), rel=0.012)
    assert line.effective_er == pytest.approx(4.0)
    assert line.delay == pytest.approx(6.671, abs=0.001)


@pytest.mark.parametrize("w, s, b", [(0.1, 0.1, 0.4), (0.1, 0.3, 0.4), (0.2, 0.1, 0.5)])
def test_differential_stripline(w, s, b):
    half = ((b / 2, 4.0),)
    line = solve(CrossSection(width=w, gap=s, thickness=THIN, below=half, above=half,
                              plane_above=True, fill_er=4.0))
    assert line.impedance == pytest.approx(2 * coupled_stripline_odd(w, s, b, 4.0), rel=0.012)


def test_things_that_lower_impedance():
    base = dict(width=0.1, gap=0.1, below=((0.25, 4.2),))
    plain = solve(CrossSection(thickness=0.035, **base)).impedance
    assert solve(CrossSection(thickness=0.07, **base)).impedance < plain
    assert solve(CrossSection(thickness=0.035, mask=(0.01, 3.3), **base)).impedance < plain
    assert solve(CrossSection(thickness=0.035, side_left=0.1, side_right=0.1, **base)).impedance < plain


def test_far_copper_beside_a_track_does_not_matter():
    base = dict(width=0.1, thickness=0.035, below=((0.1, 4.2),))
    near_none = solve(CrossSection(side_left=2.0, side_right=2.0, **base)).impedance
    assert near_none == pytest.approx(solve(CrossSection(**base)).impedance, rel=0.01)


def test_finer_grid_changes_little():
    section = CrossSection(width=0.1, gap=0.1, thickness=0.035, below=((0.254, 4.2),), mask=(0.01, 3.3),
                           side_left=0.15, side_right=0.15)
    assert solve(section).impedance == pytest.approx(solve(section, detail=30).impedance, rel=0.01)


def test_track_without_any_return_is_rejected():
    with pytest.raises(ValueError):
        solve(CrossSection(width=0.1, thickness=0.035, below=((0.2, 4.2),), plane_below=False))
