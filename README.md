# sipi

Signal and power integrity checks for circuit boards. It reads KiCad and Altium boards and
checks their fast signals and power rails.

    pip install numpy scipy olefile
    python -m sipi examples/hdmi-mipi-bridge/antmicro-hdmi-mipi-bridge-hw.kicad_pcb --html report.html

It needs Python 3.9 or newer. Keep the `.kicad_pro` file beside the board, because the target
impedance comes from its net classes. To run the tests: `pip install pytest`, then `python -m pytest`.
Set `KICAD_CLI` to KiCad 10's `kicad-cli` if the Altium test is skipped.

## Altium boards

    python -m sipi examples/titan/003-00004.PcbDoc --impedance "PER0*=100" --html titan.html

This needs [KiCad 10](https://www.kicad.org/download/) or newer installed, because its command line converts the board.
Altium itself is not needed. If KiCad is not found, give its program with `--kicad-cli`. Your file is not changed.

- Net classes and the length rules for differential pairs are read from the Altium file. Rules with conditions that
  sipi cannot read are named in the report. A target impedance in the rules is not read, so give it with
  `--impedance SIGNAL=OHMS`.
  `*` matches anything, and the option can be repeated. It also works for KiCad boards.
- Positions in the report are Altium's own, in millimetres.
- Internal planes are filled by KiCad with its own clearances, so their openings can differ slightly from Altium's.
- On the Titan example, track lengths and vias matched the values stored in the Altium file.

New here, or on another computer? Start with [docs/new-computer.md](docs/new-computer.md). What is done and open is in
[docs/status.md](docs/status.md).

## Button in KiCad

`kicad-plugin` adds a button to KiCad 10's PCB Editor that checks the open board, saved or not, and shows the report
in your browser. It also puts every open problem in KiCad's list of design rule violations (Inspect > Design Rules
Checker), where a click takes you to the place. The next run replaces them, and KiCad's own Run DRC clears them.

1. Copy the `kicad-plugin` folder into `Documents/KiCad/10.0/plugins` (on Linux, `~/.local/share/kicad/10.0/plugins`).
2. In KiCad, open Preferences > Preferences > Plugins and tick Enable KiCad API.
3. Restart the PCB Editor. The button appears once KiCad has downloaded the Python packages, which takes a minute or two.

## Buttons in Altium

`altium-script` checks the open board from Altium Designer and marks the problems on it. **It has not been tried in
Altium yet**, so try it on a copy of a board first. It needs `sipi.exe` (see below) and KiCad 10.

1. In Altium, open `altium-script/sipi.PrjScr` with File > Open.
2. Open your board, then run CheckBoard with File > Run Script. The first time, it asks where `sipi.exe` is. sipi opens
   and checks the saved board.
3. Back in Altium, run ShowProblems. Every problem gets a circle and a label on an empty mechanical layer, which is then
   named "sipi". ClearProblems takes them away again. Leave that layer out of the files you send to the factory.

To get real buttons, right-click a toolbar in Altium, choose Customize, and drag the three scripts onto it.

A problem of a whole signal, such as its impedance, is marked in the middle of the signal's longest track.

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
| Impedance | the middle value along the track is within 10% of the target from the net class name, such as `100ohm`, or from `--impedance` | `--tolerance` |
| Length mismatch | the two sides of a pair arrive within 2 ps | `--max-skew` |
| Return plane | no more than 0.5 mm of track lacks a plane on the next layer, and no split is crossed | `--max-plane-gap` |
| Crosstalk | the two strongest neighbours together couple in no more than 5% of their voltage | `--max-crosstalk`, `--data-rate` |
| Way back at a via | where a signal changes layer and its plane changes too, a via joins the two planes within 5 mm, or a capacitor if they are different nets | `--max-return-via` |
| Unused via | no more than 7.62 mm divided by the data rate in Gb/s continues past the layers in use | `--data-rate` |

Where a pair has no target, its name can tell the interface, and sipi then assumes the usual value: 90 ohm for USB,
85 to 100 ohm for PCI Express, and 100 ohm for HDMI, DisplayPort, SATA, MIPI, LVDS and Ethernet. The report marks these
with a star. Memory is left out, because its impedance depends on the memory controller. `--no-typical-targets` turns
this off.

An Altium board's own length rules replace the general mismatch limit for the pairs they cover, unless you give
`--ignore-board-rules`.

The defaults are general starting points. Use the limits of your interface or manufacturer where you have them.
The command returns 0 when nothing fails, 1 when a check fails and 2 when the board cannot be read.

Impedance comes from a 2D field solver that uses the board's own stackup, solder mask, track spacing and nearby
copper. On 492 published reference cross-sections (kisi's `validation/cst_xs`), it was within 1.3% of
CST Studio Suite for 90% of them, with a median difference of 0.6%.

Where impedance misses its target, the report suggests a track width or a gap that reaches it on each layer, solved with
the same field solver. For an Altium board it also says when a suggestion is outside the board's own width and gap
rules. Where crosstalk is too high, it gives the clear space that would meet the limit.

"After factory" is the range of impedance if track widths come out up to 20% and the insulation up to 10% off, as
manufacturers such as [JLCPCB](https://jlcpcb.com/capabilities/pcb-capabilities) (tracks) and
[MADPCB](https://madpcb.com/tolerances/) (insulation) state. It does not change the result, but a note says when a
signal that passes could leave its tolerance. `--width-variation` and `--height-variation` set your factory's values.

Crosstalk covers tracks on the same layer, up to 1 mm away. It takes every neighbour that is not a supply to switch as
fast as the fastest signal on the board (5 Gb/s unless you say otherwise, with a rise time of a third of a bit), and
both ends of every track to be terminated. So a slow neighbour gives less than the report says, and a neighbour with a
higher voltage than the signal does more harm than the percentage suggests. Tests compare the coupling with the exact
result for thin tracks between two planes (within 5%), and the total with a simulation in time (within 12%).

The 5 mm for the return via follows [TI's advice](https://www.ti.com/document-viewer/lit/html/SPRAAR7J/GUID-AD6D2D54-84AC-47F5-A2ED-87883A148A25)
of 200 mil, where closer is better. The unused via limit is the cautious
[rule of 0.3 inch divided by the data rate](https://www.signalintegrityjournal.com/articles/2962-fixing-the-problem-of-stubs).
The 5% for crosstalk is a general starting point.

## Power checks

A board file does not say how much current each chip draws, so you give that once:

    python -m sipi board.kicad_pcb --power-template board.power.json

This finds the likely sources, regulators, beads and chips, and leaves `null` where the board does not say.
Fill in the currents (`amps`), bead resistances (`ohms`) and minimum voltages, and delete lines that do not apply.
The checks then use the file whenever it sits beside the board. For a switching regulator, add `"efficiency": 0.9`.

| Check | Passes when |
|---|---|
| Voltage drop | the worst pin gets at least `min_volts`, or 97% of the supply when none is given |
| Current in the copper | no via, track or narrow part of a copper area warms by more than 20 °C, by the IPC-2221 formula |
| Capacitors | the supply's impedance from 1 to 20 MHz lets half the current switch at once for a 5% voltage change, and every pin has a capacitor within 5 mm |

The voltage drop solves the current through copper areas, tracks and vias on all layers, including beads and the
ground return. Tests compare it with resistances worked out by hand. On 15 paths through real planes of the
Titan board, a separate finite element solver (scikit-fem) agreed to about 2% on 14 and within 7% on the other. The current check uses the same solution, so it knows how
vias side by side really share the current. It counts vias as inner copper with 0.02 mm of plating, and `"rise_celsius"` in
the power file changes the 20 °C. Where something carries too much, the report gives the width or the number of vias
that would be enough.

Supply impedance is an estimate, drawn from 10 kHz to 100 MHz for each chip. It covers capacitors, the capacitance between
planes, beads and links with what lies behind them, and the regulator. Ceramic capacitors count for 70% of their marked
value. The inductances, beads (1 µH beside 600 ohm) and regulators (10 milliohm, rising above 100 kHz) are typical ones,
because a board file does not give them.

The currents in the sample's power file come from datasheets, and its guesses are marked with `"estimate": true`.

## Board factories

    python -m sipi board.kicad_pcb --factory "JLCPCB JLC04161H-3313"

This checks the board with the layers that a factory really uses in place of its own, and shows the impedance of every
signal both ways. In the app, choose one under Board factory, or type in the layers that another factory gives you.

There are profiles for common 1.6 mm boards with 4 and 6 layers from [JLCPCB](https://jlcpcb.com/impedance),
[PCBWay](https://www.pcbway.com/multi-layer-laminated-structure.html) and
[OSH Park](https://docs.oshpark.com/services/four-layer/), copied from their pages on 2026-12-24. Factories change their
layers, so confirm them before you order. JLCPCB's page gives 4.6 as the dielectric constant of every core, while other
lists of its layers give about 4.4 for some. That moves the impedance of tracks on inner layers by 2% at most.

## Share the results

    python -m sipi board.kicad_pcb --pdf report.pdf --xlsx report.xlsx

In the app, use **Save report**. The PDF is made by Microsoft Edge, which Windows has, or by Google Chrome. The
spreadsheet opens in Excel, LibreOffice and Google Sheets, and has every table on a sheet of its own.

## Compare versions and accept problems

    python -m sipi new.kicad_pcb --compare old.kicad_pcb

The report then starts with what is new, worse, better and fixed. Both boards are checked with the same limits, targets
and currents. A problem that is gone because its signal was removed, or because a check could not run, is listed as
that and not as fixed.

    python -m sipi board.kicad_pcb --accept USB Crosstalk "runs together for 2 mm only"

An accepted problem no longer fails, and the report lists it with its reason. It comes back once it is more than 5%
worse than when it was accepted. The list is kept in `board.accepted.json` beside the board, so that it can go into
version control. In the app, both are at the top of the left side.

## Limits

- Pairs and rails are recognised from net names (`_P`/`_N`, `+`/`-`, `3V3`, `VDD`, ...).
- Lengths leave out via height and stop at series parts. Nets with branches may need measuring by hand.
- Connectors, losses, the impedance of vias and crosstalk between layers are not modelled, and dielectric constants are taken as fixed.
- Solder mask is assumed to have a dielectric constant of 3.3 when the board does not give one.
- Voltages assume that regulators give exactly their stated output. Heat is not checked.
- In a KiCad board, copper areas must be filled before saving.

## Licence

Apache License 2.0, see [LICENSE](LICENSE).

`examples/hdmi-mipi-bridge` is from https://github.com/antmicro/hdmi-mipi-bridge
(Copyright Antmicro, Apache License 2.0) and keeps its own licence file.

`examples/titan/003-00004.PcbDoc` is the unchanged Titan PCI Express board from https://github.com/jsloan256/titan
(commit 015399f), licensed under [CC BY 4.0](examples/titan/LICENSE).
