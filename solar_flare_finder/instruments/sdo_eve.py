import csv
import gzip
import io
import re
from datetime import datetime, timedelta
from functools import lru_cache

from astropy.io import fits

from solar_flare_finder.core import InstrumentSpec, Window
from solar_flare_finder.core.utils import now

from .base import Instrument, NoData, days
from .sources import fetch, flag_runs, listing, today

EXPOSURE_HOURS = "https://lasp.colorado.edu/eve/data_access/evewebdata/interactive/megsb_daily_exposure_hours.csv"
ESP_DAILY = "https://lasp.colorado.edu/eve/data_access/eve_data/products/level1/esp"
ESP_FINAL = timedelta(days=5)  # until then, each daily file is replaced every day


class MEGSA(Instrument):
    """MEGS-A observed the full Sun continuously until it failed."""

    spec = InstrumentSpec("MEGSA", "SDO", datetime(2010, 4, 30), datetime(2014, 5, 27))

    def windows(self, start, end):
        return [Window(self.spec.operational_start, self.spec.operational_end)]


class MEGSB(Instrument):
    """MEGS-B is exposed for a few hours a day to slow its degradation."""

    spec = InstrumentSpec("MEGSB", "SDO", datetime(2010, 4, 30), None)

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


class ESP(Instrument):
    """EVE's photometer observes the full Sun continuously, except in eclipse."""

    spec = InstrumentSpec("ESP", "SDO", datetime(2010, 4, 30), None)
    recheck = False  # the files are 11 MB a day and do not change once final

    def windows(self, start, end):
        return [w for day in days(start, end) for w in _esp_day(day)]


@lru_cache(maxsize=2)
def _esp_day(day: datetime) -> list[Window]:
    if day > now() - ESP_FINAL:
        raise NoData(f"The ESP file for {day:%Y-%m-%d} is not final yet")
    return parse_esp(download_esp(day), day)


def download_esp(day: datetime, **options) -> bytes:
    folder = f"{ESP_DAILY}/{day:%Y}/"
    pattern = rf"esp_L1_{day:%Y%j}_\d+\.fit\.gz"
    names = [n for n in listing(folder, **options) if re.fullmatch(pattern, n)]
    if not names:
        raise NoData(f"No ESP file for {day:%Y-%m-%d}")
    return fetch(folder + max(names), **options)


def parse_esp(content: bytes, day: datetime) -> list[Window]:
    with fits.open(io.BytesIO(gzip.decompress(content))) as hdus:
        data = hdus[1].data
        good = (data["L1C_FLAGS"] == 0) & (data["QD"] > 0)
        return [
            Window(day + timedelta(seconds=a), day + timedelta(seconds=b))
            for a, b, ok in flag_runs(data["SOD"], good, step=0.25)
            if ok
        ]
