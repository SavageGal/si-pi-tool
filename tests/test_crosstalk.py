import math

import numpy as np
import pytest
from scipy.special import ellipk

from sipi.crosstalk import Noise, coupling, matrices
from sipi.fieldsolver import CrossSection, solve

OUTER = CrossSection(width=0.15, thickness=0.035, below=((0.1, 4.2),))
INNER = CrossSection(width=0.1, thickness=1e-4, below=((0.2, 4.0),), above=((0.2, 4.0),), plane_above=True, fill_er=4.0)


def cohn(width, space, height):
    """Exact even and odd impedance, without the constant, of thin tracks midway between planes."""
    a, b = math.tanh(math.pi * width / 2 / height), math.tanh(math.pi * (width + space) / 2 / height)
    return [ellipk(1 - k * k) / ellipk(k * k) for k in (a * b, a / b)]


@pytest.mark.parametrize("space", [0.1, 0.2, 0.3])
def test_matches_the_exact_result_between_planes(space):
    even, odd = cohn(0.1, space, 0.4)
    near, far = coupling(INNER, space, 0.1)
    assert near == pytest.approx((even - odd) / (even + odd) / 2, rel=0.05)
    assert far < 1e-3  # there is none where all of the insulation is the same


def test_matrix_agrees_with_the_pair_solver():
    c, l = matrices(OUTER, ((0, 0.15), (0.3, 0.45)), 12)
    odd = 2 * math.sqrt((l[0, 0] - l[0, 1]) / (c[0, 0] - c[0, 1]))
    pair = solve(CrossSection(width=0.15, thickness=0.035, below=((0.1, 4.2),), gap=0.15))
    assert odd == pytest.approx(pair.impedance, rel=0.01)


def simulate(tracks, length, rise, drive, seen):
    """Step through the line equations in time; the largest voltage seen at the near and the far end."""
    c, l = matrices(OUTER, tracks)
    victims = len(tracks) - len(drive)
    match = np.zeros_like(c)  # both groups end in their own characteristic impedance
    for part in (slice(0, victims), slice(victims, None)):
        values, vectors = (a.real for a in np.linalg.eig(c[part, part] @ l[part, part]))
        match[part, part] = np.linalg.inv(np.linalg.inv(c[part, part]) @ vectors @ np.diag(np.sqrt(values)) @ np.linalg.inv(vectors))
    dx = length / 300 * 1e-3
    dt = 0.9 * dx * math.sqrt(np.linalg.eigvals(l @ c).real.min())
    v, i = np.zeros((len(tracks), 301)), np.zeros((len(tracks), 300))
    source = np.r_[np.zeros(victims), drive]
    half = c * dx / 2 / dt
    left, right = np.linalg.inv(half + match / 2), half - match / 2
    inner, series = dt / dx * np.linalg.inv(c), dt / dx * np.linalg.inv(l)
    near = far = 0.0
    for step in range(int(3 * length * 7e-12 / dt + 2 * rise * 1e-12 / dt)):
        level = min(step * dt / (rise * 1e-12), 1.0)
        v[:, 1:-1] -= inner @ (i[:, 1:] - i[:, :-1])
        v[:, 0] = left @ (right @ v[:, 0] - i[:, 0] + 2 * match @ source * level)
        v[:, -1] = left @ (right @ v[:, -1] + i[:, -1])
        i -= series @ (v[:, 1:] - v[:, :-1])
        near, far = max(near, abs(seen @ v[:victims, 0])), max(far, abs(seen @ v[:victims, -1]))
    return near, far


SINGLE, PAIR = ((0, 0.15), (0.35, 0.5)), ((0, 0.15), (0.3, 0.45), (0.65, 0.8), (0.95, 1.1))


@pytest.mark.parametrize("tracks, section, args, drive, seen", [
    (SINGLE, OUTER, (0.2, 0.15), [1.0], [1.0]),
    (PAIR, CrossSection(width=0.15, thickness=0.035, below=((0.1, 4.2),), gap=0.15), (0.2, 0.15, 0.15, 0.15),
     [0.5, -0.5], [1.0, -1.0])])
@pytest.mark.parametrize("length", [3, 20])
def test_matches_a_simulation_in_time(tracks, section, args, drive, seen, length):
    near, far = simulate(tracks, length, 66, np.array(drive), np.array(seen))
    noise = Noise()
    noise.add("A", length, *coupling(section, *args))
    share = noise.worst(66, solve(section).delay)[0][0]
    assert share == pytest.approx(max(near, far), rel=0.12)


def test_near_end_counts_only_what_fits_in_the_rise_time():
    noise = Noise()
    noise.add("A", 1, 0.10, 0)
    noise.add("A", 50, 0.02, 0)
    assert noise.worst(rise=50, delay=5)[0] == (pytest.approx((0.10 + 4 * 0.02) / 5), "A", 51)
