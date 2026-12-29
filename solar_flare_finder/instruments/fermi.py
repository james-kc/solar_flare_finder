import io
import re
from datetime import datetime, timedelta
from functools import lru_cache

from astropy import units as u
from astropy.io import fits
from astropy.time import Time

from solar_flare_finder.core import InstrumentSpec, Window

from .base import Instrument, NoData, days
from .sources import fetch, flag_runs

DAILY = "https://heasarc.gsfc.nasa.gov/FTP/fermi/data/gbm/daily"
SUN_VISIBLE = 1
IN_SAA = 2


class FERMI(Instrument):
    """GBM sees the whole sky except the part behind the Earth."""

    spec = InstrumentSpec("FERMI", "Fermi", datetime(2008, 6, 11), None)

    def windows(self, start, end):
        return [w for day in days(start, end) for w in _day(day)]


@lru_cache(maxsize=2)
def _day(day: datetime) -> list[Window]:
    folder = f"{DAILY}/{day:%Y/%m/%d}/current/"
    names = re.findall(r"glg_poshist_all_\d+_v\d+\.fit", fetch(folder).decode())
    if not names:
        raise NoData(f"No Fermi position history for {day:%Y-%m-%d}")
    return parse_position_history(fetch(folder + max(names)))


def parse_position_history(content: bytes) -> list[Window]:
    with fits.open(io.BytesIO(content)) as hdus:
        table = hdus["GLAST POS HIST"]
        seconds, flags = table.data["SCLK_UTC"], table.data["FLAGS"]
        header = table.header
        reference = Time(header["MJDREFI"], header["MJDREFF"], format="mjd", scale="tt")
        # Mission time counts leap seconds, so convert the first sample properly
        # and count from there. A leap second inside a day is ignored.
        first = (reference + seconds[0] * u.s).utc.to_datetime()
        observing = ((flags & SUN_VISIBLE) > 0) & ((flags & IN_SAA) == 0)
        return [
            Window(first + timedelta(seconds=a), first + timedelta(seconds=b))
            for a, b, ok in flag_runs(seconds - seconds[0], observing, step=1)
            if ok
        ]
