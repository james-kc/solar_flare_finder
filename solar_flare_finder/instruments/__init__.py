"""Every supported instrument. To add one, write an adapter and list it here."""

from .fermi import FERMI
from .hinode import EIS, SOT, XRT
from .iris import IRIS
from .rhessi import RHESSI
from .sdo_eve import MEGSA, MEGSB

INSTRUMENTS = {cls.spec.code: cls() for cls in (RHESSI, FERMI, MEGSA, MEGSB, EIS, XRT, SOT, IRIS)}
