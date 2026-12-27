import csv
from datetime import datetime, timedelta
from functools import lru_cache

from solar_flare_finder.core import InstrumentSpec, Window

from .base import Instrument, NoData, days
from .sources import fetch, today

EXPOSURE_HOURS = "https://lasp.colorado.edu/eve/data_access/evewebdata/interactive/megsb_daily_exposure_hours.csv"


class MEGSA(Instrument):
    """MEGS-A observed the full Sun continuously until it failed."""

    spec = InstrumentSpec("MEGSA", datetime(2010, 4, 30), datetime(2014, 5, 27))

    def windows(self, start, end):
        return [Window(self.spec.operational_start, self.spec.operational_end)]


class MEGSB(Instrument):
    """MEGS-B is exposed for a few hours a day to slow its degradation."""

    spec = InstrumentSpec("MEGSB", datetime(2010, 4, 30), None)

    def windows(self, start, end):
        exposures = _exposures(today())
        out = []
        for day in days(start, end):
            if day not in exposures:
                raise NoData(f"No MEGS-B exposure hours for {day:%Y-%m-%d}")
            out += exposures[day]
        return out


@lru_cache(maxsize=1)
def _exposures(_day: str) -> dict[datetime, list[Window]]:
    return parse_exposures(fetch(EXPOSURE_HOURS).decode())


def parse_exposures(text: str) -> dict[datetime, list[Window]]:
    """Rows are date, day of year, hours. Hours look like "12-14 20", or -1 for none."""
    out = {}
    for row in csv.reader(text.splitlines()[1:]):
        day = datetime.fromisoformat(row[0].strip())
        out[day] = []
        for hours in row[2].split():
            if hours == "-1":
                continue
            first, _, last = hours.partition("-")
            # Hours are inclusive: 12-14 means 12:00 to 15:00.
            out[day].append(
                Window(
                    day + timedelta(hours=int(first)), day + timedelta(hours=int(last or first) + 1)
                )
            )
    return out
