# sipi

Signal and power integrity checks for circuit boards. This early version reads a KiCad board and
checks its fast signals and power rails. Altium boards are not covered yet.

    pip install numpy scipy
    python -m sipi examples/hdmi-mipi-bridge/antmicro-hdmi-mipi-bridge-hw.kicad_pcb --html report.html

It needs Python 3.9 or newer. Keep the `.kicad_pro` file beside the board, because the target
impedance comes from its net classes. To run the tests: `pip install pytest`, then `python -m pytest`.

## Desktop app

    pip install ".[app]"
    python -m sipi.app

Open a board, fill in the chip currents on the left and press **Check board**. **Save values** writes them to the
power file described below, beside the board, so the app and the command line share it. Target impedances typed into
the app are remembered on your computer only. Altium boards need KiCad 10 or newer installed.

To build one Windows program that needs no Python, see `.github/workflows/windows-app.yml`. Every push runs it and
keeps the result, `sipi.exe`, with the run under GitHub's Actions tab. The program is not signed, so Windows may warn
about it the first time.

## Signal checks

They cover differential pairs, and single nets whose net class names an impedance.

| Check | Passes when | Change it with |
|---|---|---|
| Impedance | the middle value along the track is within 10% of the target in the net class name, such as `100ohm` | `--tolerance` |
| Length mismatch | the two sides of a pair arrive within 2 ps | `--max-skew` |
| Return plane | no more than 0.5 mm of track lacks a plane on the next layer, and no split is crossed | `--max-plane-gap` |

The defaults are general starting points. Use the limits of your interface or manufacturer where you have them.
The command returns 0 when nothing fails, 1 when a check fails and 2 when the board cannot be read.

Impedance comes from a 2D field solver that uses the board's own stackup, solder mask, track spacing and nearby
copper. On 492 published reference cross-sections (kisi's `validation/cst_xs`), it was within 1.3% of
CST Studio Suite for 90% of them, with a median difference of 0.6%.

## Power checks

A board file does not say how much current each chip draws, so you give that once:

    python -m sipi board.kicad_pcb --power-template board.power.json

This finds the likely sources, regulators, beads and chips, and leaves `null` where the board does not say.
Fill in the currents (`amps`), bead resistances (`ohms`) and minimum voltages, and delete lines that do not apply.
The checks then use the file whenever it sits beside the board. For a switching regulator, add `"efficiency": 0.9`.

| Check | Passes when |
|---|---|
| Voltage drop | the worst pin gets at least `min_volts`, or 97% of the supply when none is given |
| Capacitors | their impedance from 1 to 20 MHz lets half the current switch at once for a 5% voltage change, and every pin has one within 5 mm |

The voltage drop solves the current through copper areas, tracks and vias on all layers, including beads and the
ground return. Tests compare it with resistances worked out by hand. Capacitor impedance is an estimate: it uses
typical inductances and 70% of the marked value, and it leaves out the planes and the regulator.

The currents in the sample's power file come from datasheets, and its guesses are marked with `"estimate": true`.

## Limits

- Pairs and rails are recognised from net names (`_P`/`_N`, `+`/`-`, `3V3`, `VDD`, ...).
- Lengths leave out via height and stop at series parts. Nets with branches may need measuring by hand.
- Vias, connectors, losses and crosstalk are not modelled, and dielectric constants are taken as fixed.
- Solder mask is assumed to have a dielectric constant of 3.3 when the board does not give one.
- Voltages assume that regulators give exactly their stated output. Heat is not checked.
- Copper areas must be filled in KiCad before saving.

## Licence

Apache License 2.0, see [LICENSE](LICENSE).

`examples/hdmi-mipi-bridge` is from https://github.com/antmicro/hdmi-mipi-bridge
(Copyright Antmicro, Apache License 2.0) and keeps its own licence file.
