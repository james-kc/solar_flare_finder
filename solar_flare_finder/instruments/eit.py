"""EIT on SOHO. NASA lists every image until July 2006, in files of about a month."""

from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np

from solar_flare_finder.core import InstrumentSpec, Window

from .base import Instrument, NoData
from .sources import fetch, listing, read_idl

ARCHIVE = "https://sohoftp.nascom.nasa.gov/sdb/soho/eit"
LISTS_END = datetime(2006, 7, 18, 23, 47)  # the last image in the last list

# The lists do not say where a partial image was. This catalogue has the corners of each one on
# the detector. Its layout is in cat_open.pro in SolarSoft: 128 bytes a file, after a header.
CATALOGUE = f"{ARCHIVE}/lz_catalog.cat"
RECORD = np.dtype(
    {
        "names": ["name", "corners"],
        "formats": ["S18", ("<i2", 4)],  # low x, high x, low y, high y
        "offsets": [29, 66],
        "itemsize": 128,
    }
)
FULL = [1, 1024, 20, 1043]

# From detector pixels to arcsec. The Sun's centre is from the full images in the lists, where it
# moves by about 2 pixels.
ARCSEC = 2.63
CENTRE_X = 507
CENTRE_Y = 536
REPOINTED = datetime(1996, 4, 16, 23, 30)
CENTRE_Y_BEFORE = 608

# When SOHO flew upside down before the lists end, from
# https://soho.nascom.nasa.gov/data/ancillary/attitude/roll/nominal_roll_attitude.dat
UPSIDE_DOWN = [
    (datetime(2003, 7, 8, 13, 0), datetime(2003, 10, 7, 11, 10)),
    (datetime(2003, 12, 30, 19, 36), datetime(2004, 3, 30, 18, 36)),
    (datetime(2004, 6, 22, 16, 49), datetime(2004, 9, 21, 15, 54)),
    (datetime(2004, 12, 21, 16, 22), datetime(2005, 3, 22, 19, 20)),
    (datetime(2005, 6, 17, 16, 45), datetime(2005, 9, 8, 19, 45)),
    (datetime(2005, 12, 15, 18, 52), datetime(2006, 3, 13, 16, 42)),
    (datetime(2006, 6, 6, 18, 46), datetime(2006, 9, 11, 15, 17)),
]


class EIT(Instrument):
    """Most images show the full Sun, so they count even when a flare has no position."""

    spec = InstrumentSpec(
        "EIT", "SOHO", datetime(1996, 1, 1), None, needs_pointing=True, snapshots=True
    )

    def windows(self, start, end):
        if end > LISTS_END:
            raise NoData(f"The EIT lists end on {LISTS_END:%Y-%m-%d}")
        # A name has the time of the first image, so each list lasts until the next one starts.
        names = [n for n in listing(f"{ARCHIVE}/lz_genxcat/") if n.startswith("eitlz_")]
        if not names:
            raise RuntimeError("NASA's directory has no EIT lists")
        starts = [datetime.strptime(n[6:19], "%Y%m%d_%H%M") for n in names]
        ends = [*starts[1:], datetime.max]
        return [
            w for n, a, b in zip(names, starts, ends) if a <= end and b >= start for w in _list(n)
        ]


@lru_cache(maxsize=2)
def _list(name: str) -> list[Window]:
    images = {}  # by time, because a few are listed twice
    for row in read_idl(fetch(f"{ARCHIVE}/lz_genxcat/{name}")):
        kind = row["OBJECT"].strip()
        if kind not in (b"full FOV", b"partial FOV"):  # dark, calibration lamp or readout test
            continue
        time = datetime(1858, 11, 17) + timedelta(int(row["MJD"]), milliseconds=int(row["TIME"]))
        position = _position(row["FILENAME"], time) if kind == b"partial FOV" else ()
        # The lists have no exposure times, and a window cannot be empty.
        images[time] = Window(time, time + timedelta(milliseconds=1), *position, image=True)
    return list(images.values())


@lru_cache(maxsize=1)
def _corners() -> dict[bytes, list[int]]:
    """The corners of each file's images on the detector, apart from full ones. A 70 MB download."""
    records = np.frombuffer(fetch(CATALOGUE), RECORD)[1:]
    records = records[(records["corners"] != FULL).any(axis=1)]
    return dict(zip(records["name"].tolist(), records["corners"].tolist()))


def _position(file_name: bytes, time: datetime) -> tuple[float, float, float, float]:
    """The centre and size of a partial image in arcsec."""
    left, right, bottom, top = _corners()[file_name]
    x = (left + right) / 2 - CENTRE_X
    y = (bottom + top) / 2 - (CENTRE_Y_BEFORE if time < REPOINTED else CENTRE_Y)
    if any(a <= time < b for a, b in UPSIDE_DOWN):
        x, y = -x, -y
    return tuple(ARCSEC * v for v in (x, y, right - left + 1, top - bottom + 1))
