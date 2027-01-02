import io
import re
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
# After the energy band: x, y, distance from the centre, active region, and flags with P1 for a
# valid position. Not counted from the start, because the columns before it can run together.
POSITION = re.compile(r"\s\d+-\d+\s+(-?\d+)\s+(-?\d+)\s+\d+\s+\d+\s.*\bP1\b")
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
def _flare_list() -> str:
    return fetch(FLARE_LIST).decode("latin-1")


@lru_cache(maxsize=1)
def _flares() -> list[tuple[datetime, datetime]]:
    return parse_flare_list(_flare_list())


def flare_positions() -> list[tuple[datetime, float, float]]:
    """(peak time, x, y) for each flare with a valid position, in order of time."""
    positions = parse_flare_positions(_flare_list())
    if not positions:
        raise RuntimeError("No positions in the RHESSI flare list")
    return positions


def _rows(text: str):
    """Each line of the list with its start, peak and end."""
    for line in text.splitlines():
        cells = line.split()
        if len(cells) > 6 and cells[0].isdigit() and cells[1].count("-") == 2:
            # Not the duration column: it has overflowed in a few rows.
            start, *later = (
                datetime.strptime(f"{cells[1]} {time}", "%d-%b-%Y %H:%M:%S") for time in cells[2:5]
            )
            yield line, start, *(t if t >= start else t + timedelta(days=1) for t in later)


def parse_flare_list(text: str) -> list[tuple[datetime, datetime]]:
    """Start and end of each flare."""
    return [(start, end) for _, start, _, end in _rows(text)]


def parse_flare_positions(text: str) -> list[tuple[datetime, float, float]]:
    out = []
    for line, _, peak, _ in _rows(text):
        found = POSITION.search(line)
        if found and (found[1], found[2]) != ("0", "0"):  # a few rows marked valid have no position
            out.append((peak, float(found[1]), float(found[2])))
    return sorted(out)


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
