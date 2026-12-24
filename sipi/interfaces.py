"""Typical differential impedances of common interfaces, recognised by signal name.

They stand in for a target when neither the user nor the board gives one, so
they always show as assumed. Memory is left out on purpose, because its
impedance is set by the memory controller and differs from board to board.

Sources: Texas Instruments SPRAAR7 (USB, PCI Express, SATA, HDMI, CSI, SGMII)
and SLLA414 (DisplayPort). The others use the usual 100 ohm of their cables,
terminations and connectors.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Interface:
    name: str
    low: float  # ohms, differential
    high: float


def _names(pattern):
    # Whole words only, but a lane or port number may follow.
    return re.compile(rf"(?<![A-Z0-9])(?:{pattern})(?![A-Z])", re.I)


_KNOWN = [
    # USB4 needs 85 ohm, but the name can also mean the fourth port.
    (_names(r"USB(?!4)(?:SS|HS|C|DP|DM)?\d*"), Interface("USB", 90, 90)),
    (_names(r"PCI_?E(?:X\d+)?\d*|PE[RT][PN]?\d+"), Interface("PCI Express", 85, 100)),  # 85 from generation 3 on
    (_names(r"HDMI\d*|TMDS\d*"), Interface("HDMI", 100, 100)),
    (_names(r"DISPLAYPORT\d*|E?DP\d*_(?:ML|TX|RX|LANE|AUX)\d*"), Interface("DisplayPort", 100, 100)),
    (_names(r"SATA\d*"), Interface("SATA", 100, 100)),
    (_names(r"MIPI\d*|[CD]SI\d*|DPHY\d*"), Interface("MIPI", 100, 100)),
    (_names(r"LVDS\d*"), Interface("LVDS", 100, 100)),
    (_names(r"ETH(?:ERNET)?\d*|MDI\d*|SGMII\d*"), Interface("Ethernet", 100, 100)),
]


def interface_of(*names):
    """The interface that the first recognised name belongs to, or None.

    The last match in a name wins, because sheet names come first in KiCad:
    "/USB hub/ETH_TX" is an Ethernet signal.
    """
    for name in names:
        found = [(m.start(), i) for i, (pattern, _) in enumerate(_KNOWN) for m in pattern.finditer(name)]
        if found:
            return _KNOWN[max(found)[1]][1]
    return None
