# Start on another computer

Everything is in this repository. The branch `share-and-factories` has all the work so far. `main` is older, and does
not have the crosstalk, via, factory and sharing features yet.

## The button in KiCad

You need KiCad 10 and an internet connection.

1. Download [the project as a zip](https://github.com/SavageGal/si-pi-tool/archive/refs/heads/share-and-factories.zip)
   and unpack it.
2. Copy the folder `kicad-plugin` from it into `Documents\KiCad\10.0\plugins`. Make the `plugins` folder if it is not
   there. On Linux, the place is `~/.local/share/kicad/10.0/plugins`.
3. In KiCad, open Preferences > Preferences > Plugins and tick **Enable KiCad API**.
4. Close KiCad and open it again, then open a board in the PCB Editor. KiCad downloads what the button needs, which
   takes a few minutes the first time. Then **Check signals and power** appears in the toolbar.

A click checks the open board, shows the report in the web browser and lists the problems under Inspect > Design Rules
Checker.

To get a later version, copy the folder again. If the button still shows the old checks, close KiCad, delete the folder
`%LOCALAPPDATA%\KiCad\10.0\python-environments\com.github.savagegal.sipi`, and open KiCad again.

The button does not know the chip currents, so it checks power only if the board has a `.power.json` file beside it.
Make that file in the app with **Save values**.

## The Windows app

It needs no installation. Sign in to GitHub, open
[the latest builds](https://github.com/SavageGal/si-pi-tool/actions/workflows/windows-app.yml?query=branch%3Ashare-and-factories),
choose the newest one with a green tick, and download `sipi-windows` at the bottom of its page. Unpack the zip and start
`sipi.exe`. The program is not signed, so Windows may ask first. Altium boards also need KiCad 10.

Builds are deleted after about three months. Any new push makes a fresh one.

## What stays on the old computer

Settings of the app are not in the repository: recent boards, target impedances and the chosen factory. Neither are your
own boards. Copy each board together with its `.power.json` and `.accepted.json` files, if it has them.

## To change the code

    git clone -b share-and-factories https://github.com/SavageGal/si-pi-tool
    cd si-pi-tool
    pip install ".[app,test]"
    python -m pytest tests
    python -m sipi.app
