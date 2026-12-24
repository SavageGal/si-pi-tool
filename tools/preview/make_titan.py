"""Turn the Altium example's report into the page published as a preview."""
from pathlib import Path

base = Path(__file__).resolve().parent
examples = base.parent.parent / "examples"
page = (examples / "titan/report.html").read_text(encoding="utf-8")
title = "<title>003-00004</title>"
assert page.count(title) == 1
page = page.replace(title, "<title>Altium board check</title>\n"
    '<meta name="claude:search" content="Signal and power integrity report for an Altium circuit board, the Titan '
    'PCI Express card. Shows a map of the board tracks coloured by pass or fail, tables of impedance, length mismatch '
    'and plane breaks, and the board stackup. Made by the open source si-pi-tool.">')
light = page.split(":root{color-scheme:light dark;")[1].split("}")[0]
dark = page.split("(prefers-color-scheme:dark){:root{")[1].split("}")[0]
page = page.replace("</style>", f":root[data-theme=light]{{color-scheme:light;{light}}}"
                    f":root[data-theme=dark]{{color-scheme:dark;{dark}}}</style>", 1)
page = page.replace("</body>", '<p style="margin-top:40px">Made with <a href="https://github.com/SavageGal/si-pi-tool">'
    'si-pi-tool</a>. Board design: <a href="https://github.com/jsloan256/titan">Titan</a> '
    'by jsloan256, licensed under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>.</p></body>')
page = page.replace("<h1>003-00004</h1>", "<h1>Titan PCI Express card</h1>")
(base / "titan.html").write_text(page, encoding="utf-8")
