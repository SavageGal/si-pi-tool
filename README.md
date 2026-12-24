# sipi

Signal and power integrity checks for circuit boards. This early version reads a KiCad board and
checks its fast signals. Power checks and Altium boards are not covered yet.

    pip install numpy scipy
    python -m sipi examples/hdmi-mipi-bridge/antmicro-hdmi-mipi-bridge-hw.kicad_pcb --html report.html

It needs Python 3.9 or newer. Keep the `.kicad_pro` file beside the board, because the target
impedance comes from its net classes. To run the tests: `pip install pytest`, then `python -m pytest`.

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

## Limits

- Pairs and rails are recognised from net names (`_P`/`_N`, `+`/`-`, `3V3`, `VDD`, ...).
- Lengths leave out via height and stop at series parts. Nets with branches may need measuring by hand.
- Vias, connectors, losses and crosstalk are not modelled, and dielectric constants are taken as fixed.
- Solder mask is assumed to have a dielectric constant of 3.3 when the board does not give one.
- Copper areas must be filled in KiCad before saving.

## Licence

Apache License 2.0, see [LICENSE](LICENSE).

`examples/hdmi-mipi-bridge` is from https://github.com/antmicro/hdmi-mipi-bridge
(Copyright Antmicro, Apache License 2.0) and keeps its own licence file.
