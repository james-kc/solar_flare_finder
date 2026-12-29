import io
from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np
from astropy.io import fits

from solar_flare_finder.core import InstrumentSpec, Window

from .base import Instrument, NoData, days
from .sources import fetch, flag_runs, listing

# A mirror of hesperia.gsfc.nasa.gov/hessidata, which refuses some connections.
MIRROR = "https://umbra.nascom.nasa.gov/rhessi/hessidata"
CATALOGUE = f"{MIRROR}/metadata/catalog/"
# The flare flag in the daily files is empty. SolarSoft fills it from this list.
FLARE_LIST = f"{MIRROR}/dbase/hessi_flare_list.txt"
EPOCH = datetime(1979, 1, 1)


class RHESSI(Instrument):
    spec = InstrumentSpec(
        "RHESSI", "RHESSI", datetime(2002, 2, 12), datetime(2018, 8, 16), has_flare_flag=True
    )

    def windows(self, start, end):
        observing = [w for day in days(start, end) for w in _day(day)]
        flagged = [
            Window(max(w.start, a), min(w.end, b), flare_flag=True)
            for a, b in _flares()
            if a < end and b > start
            for w in observing
            if w.start < b and w.end > a
        ]
        return observing + flagged


@lru_cache(maxsize=1)
def _flares() -> list[tuple[datetime, datetime]]:
    return parse_flare_list(fetch(FLARE_LIST).decode("latin-1"))


def parse_flare_list(text: str) -> list[tuple[datetime, datetime]]:
    """Start and end of each flare. Rows are number, date, start, peak, end..."""
    out = []
    for line in text.splitlines():
        cells = line.split()
        if len(cells) > 6 and cells[0].isdigit() and cells[1].count("-") == 2:
            start = datetime.strptime(f"{cells[1]} {cells[2]}", "%d-%b-%Y %H:%M:%S")
            # Not the duration column: it has overflowed in a few rows.
            end = datetime.strptime(f"{cells[1]} {cells[4]}", "%d-%b-%Y %H:%M:%S")
            out.append((start, end if end >= start else end + timedelta(days=1)))
    return out


@lru_cache(maxsize=2)
def _day(day: datetime) -> list[Window]:
    return parse_observing_summary(download_day(day))


def download_day(day: datetime, **options) -> bytes:
    names = [n for n in listing(CATALOGUE, **options) if n.startswith(f"hsi_obssumm_{day:%Y%m%d}_")]
    if not names:
        raise NoData(f"No RHESSI observing summary for {day:%Y-%m-%d}")
    return fetch(CATALOGUE + max(names), **options)


def parse_observing_summary(content: bytes) -> list[Window]:
    first, step, observing, _ = read_observing_summary(content)
    return [
        Window(first + timedelta(seconds=a), first + timedelta(seconds=b))
        for a, b, ok in flag_runs(np.arange(len(observing)) * step, observing, step=step)
        if ok
    ]


def read_observing_summary(content: bytes):
    """The first time, the seconds between samples, whether it was observing and the counts.

    Observing means outside eclipse and the SAA, and recording counts. The counts are
    still compressed to one byte, with a column for each energy band.
    """
    with fits.open(io.BytesIO(content)) as hdus:
        info = hdus["HSI_OBSSUMMFLAGINFO"].data
        names = [name.strip() for name in info["FLAG_IDS"][0]]
        flags = hdus["HSI_OBSSUMMFLAGDATA"].data["FLAGS"]
        step = float(info["TIME_INTV"][0])
        first = EPOCH + timedelta(seconds=float(info["UT_REF"][0]))

        def flag(name):
            return flags[:, names.index(name)] > 0

        counts = hdus["HSI_OBSSUMMRATEDATA"].data["COUNTRATE"]
        counting = counts.reshape(len(counts), -1).any(axis=1)
        observing = counting & ~flag("SAA_FLAG") & ~flag("ECLIPSE_FLAG")
        return first, step, observing, np.array(counts)
