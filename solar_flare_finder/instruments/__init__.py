"""Every supported instrument. To add one, write an adapter and list it here."""

from .eit import EIT
from .fermi import FERMI
from .hinode import EIS, SOT, XRT
from .iris import IRIS
from .rhessi import RHESSI
from .sdo import AIA, HMI
from .sdo_eve import ESP, MEGSA, MEGSB
from .stix import STIX

INSTRUMENTS = {
    cls.spec.code: cls()
    for cls in (RHESSI, FERMI, STIX, AIA, HMI, MEGSA, MEGSB, ESP, EIS, XRT, SOT, IRIS, EIT)
}

# The codes of each mission's instruments, such as {"SDO": ["AIA", "HMI", ...]}
MISSIONS: dict[str, list[str]] = {}
for _code, _instrument in INSTRUMENTS.items():
    MISSIONS.setdefault(_instrument.spec.mission, []).append(_code)
