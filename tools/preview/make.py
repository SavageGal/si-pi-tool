"""Turn the sample report into the page published as a preview."""
from pathlib import Path

base = Path(__file__).resolve().parent
examples = base.parent.parent / "examples"
page = (examples / "hdmi-mipi-bridge/report.html").read_text(encoding="utf-8")
title = "<title>HDMI-MIPI Bridge</title>"
assert page.count(title) == 1
page = page.replace(title, "<title>Sample board check</title>\n"
    '<meta name="claude:search" content="Signal and power integrity report for a sample circuit board, the Antmicro '
    'HDMI-MIPI Bridge. Shows a map of the board tracks coloured by pass or fail, tables of impedance, length mismatch '
    'and plane breaks, voltage drop, capacitors, and the board stackup. Made by the open source si-pi-tool.">')
light = page.split(":root{color-scheme:light dark;")[1].split("}")[0]
dark = page.split("(prefers-color-scheme:dark){:root{")[1].split("}")[0]
page = page.replace("</style>", f":root[data-theme=light]{{color-scheme:light;{light}}}"
                    f":root[data-theme=dark]{{color-scheme:dark;{dark}}}</style>", 1)
page = page.replace("</body>", '<p style="margin-top:40px">Made with <a href="https://github.com/SavageGal/si-pi-tool">'
    'si-pi-tool</a>. Board design: <a href="https://github.com/antmicro/hdmi-mipi-bridge">hdmi-mipi-bridge</a>, '
    'copyright Antmicro, Apache License 2.0.</p></body>')
(base / "index.html").write_text(page, encoding="utf-8")
