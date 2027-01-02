from datetime import datetime

from solar_flare_finder.core import InstrumentSpec

from .base import Instrument
from .sources import hcr_windows, hinode_windows

LAUNCH = datetime(2006, 9, 26)
LAST_FILTERGRAM = datetime(2016, 2, 27)


class EIS(Instrument):
    spec = InstrumentSpec("EIS", "Hinode", LAUNCH, None, needs_pointing=True, has_slit=True)

    def windows(self, start, end):
        return hcr_windows("EIS", start, end)


class XRT(Instrument):
    spec = InstrumentSpec("XRT", "Hinode", LAUNCH, None, needs_pointing=True, snapshots=True)

    def windows(self, start, end):
        return hinode_windows("xrt", start, end)


class SOT(Instrument):
    """Filtergrams, which ended in February 2016, and spectropolarimeter scans."""

    spec = InstrumentSpec("SOT", "Hinode", LAUNCH, None, needs_pointing=True, snapshots=True)

    def windows(self, start, end):
        out = hcr_windows("SOTSP", start, end)
        if start < LAST_FILTERGRAM:
            out = out + hinode_windows("sot", start, end)
        return out
