# Where the work stands

2026-12-24. Everything below is on the branch `share-and-factories`.

## Done

- Signal checks: impedance, length mismatch, return plane, crosstalk, return vias and unused via length
- Suggested track sizes, and what the factory's usual variation does
- Power checks: voltage drop, current in copper and vias, capacitors, supply impedance over frequency
- Compare board versions, and accept problems with a reason
- Board factory profiles: JLCPCB, PCBWay and OSH Park
- Reports as web page, PDF or spreadsheet
- KiCad: a button that also marks the problems on the board
- Altium: boards are read through KiCad 10, and a script marks the problems on the board
- A Windows app

## Not tried yet

- The Altium script has never been run in Altium. Try it on a copy of a board first.
- Power checks have only been tried on the HDMI example, because the Titan example has no list of chip currents.

## Open

- Merge into `main`. When that happens, change the address in `kicad-plugin/requirements.txt` back to
  `heads/main.zip`, and update `docs/new-computer.md`.
- Ideas that were offered but not chosen: signal loss along a track, a heat estimate, and suggestions for which
  capacitor to add where.
- Left out on purpose: full 3D simulation and eye diagrams, because free tools cover them.
