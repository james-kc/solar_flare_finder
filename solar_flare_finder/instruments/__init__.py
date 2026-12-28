"""Every supported instrument. To add one, write an adapter and list it here."""

from .fermi import FERMI
from .hinode import EIS, SOT, XRT
from .iris import IRIS
from .rhessi import RHESSI
from .sdo import AIA, HMI
from .sdo_eve import ESP, MEGSA, MEGSB

INSTRUMENTS = {
    cls.spec.code: cls()
    for cls in (RHESSI, FERMI, AIA, HMI, MEGSA, MEGSB, ESP, EIS, XRT, SOT, IRIS)
}
