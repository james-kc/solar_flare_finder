from datetime import datetime

from solar_flare_finder.core import InstrumentSpec

from .base import Instrument
from .sources import hcr_windows


class IRIS(Instrument):
    spec = InstrumentSpec(
        "IRIS", "IRIS", datetime(2013, 7, 17), None, needs_pointing=True, has_slit=True
    )

    def windows(self, start, end):
        return hcr_windows("IRIS", start, end)
