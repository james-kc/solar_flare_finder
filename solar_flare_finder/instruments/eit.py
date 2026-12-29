"""EIT on SOHO, from NASA's monthly image lists until July 2006 and its catalogue after that."""

from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np

from solar_flare_finder.core import InstrumentSpec, Window

from .base import Instrument, NoData
from .sources import fetch, listing, read_idl, today

ARCHIVE = "https://sohoftp.nascom.nasa.gov/sdb/soho/eit"
LISTS_END = datetime(2006, 7, 18, 23, 48, 10)  # the catalogue's time for the last listed image

# The catalogue covers the whole mission and has the corners of partial images on the detector,
# which the lists leave out. Its times are uncorrected, usually one or two minutes late, and a few
# of its files hold several images. Its layout is in cat_open.pro in SolarSoft: 128 bytes a file,
# after a header.
CATALOGUE = f"{ARCHIVE}/lz_catalog.cat"
RECORD = np.dtype(
    {
        "names": ["day", "second", "kind", "name", "corners"],
        "formats": ["<i2", "<i4", "<i2", "S18", ("<i2", 4)],  # low x, high x, low y, high y
        "offsets": [15, 17, 21, 29, 66],
        "itemsize": 128,
    }
)
PARTIAL, FULL = 0, 1  # the others are dark and calibration lamp images

# From detector pixels to arcsec. The Sun's centre is from the full images in the lists, where it
# moves by about 2 pixels.
ARCSEC = 2.63
CENTRE_X = 507
CENTRE_Y = 536
REPOINTED = datetime(1996, 4, 16, 23, 30)
CENTRE_Y_BEFORE = 608

# shortcut: from 2010-10-29 "upright" is up to 7 degrees from solar north, which matters for about
# 25 partial images. Turn by the exact angle if there are ever more.
ROLLS = "https://soho.nascom.nasa.gov/data/ancillary/attitude/roll/nominal_roll_attitude.dat"


class EIT(Instrument):
    """Most images show the full Sun, so they count even when a flare has no position."""

    spec = InstrumentSpec(
        "EIT", "SOHO", datetime(1996, 1, 1), None, needs_pointing=True, snapshots=True
    )

    def windows(self, start, end):
        images = _listed(start, end) if start <= LISTS_END else []
        return images + _catalogued(start, end) if end > LISTS_END else images


def _listed(start: datetime, end: datetime) -> list[Window]:
    # A name has the time of the first image, so each list lasts until the next one starts.
    names = [n for n in listing(f"{ARCHIVE}/lz_genxcat/") if n.startswith("eitlz_")]
    if not names:
        raise RuntimeError("NASA's directory has no EIT lists")
    starts = [datetime.strptime(n[6:19], "%Y%m%d_%H%M") for n in names]
    ends = [*starts[1:], datetime.max]
    return [w for n, a, b in zip(names, starts, ends) if a <= end and b >= start for w in _list(n)]


@lru_cache(maxsize=2)
def _list(name: str) -> list[Window]:
    images = {}  # by time, because a few are listed twice
    for row in read_idl(fetch(f"{ARCHIVE}/lz_genxcat/{name}")):
        kind = row["OBJECT"].strip()
        if kind not in (b"full FOV", b"partial FOV"):  # dark, calibration lamp or readout test
            continue
        time = datetime(1858, 11, 17) + timedelta(int(row["MJD"]), milliseconds=int(row["TIME"]))
        corners = _corners(today())[row["FILENAME"]] if kind == b"partial FOV" else None
        images[time] = _image(time, corners)
    return list(images.values())


def _catalogued(start: datetime, end: datetime) -> list[Window]:
    """The images after the lists end, in the months from start to end."""
    records = _catalogue(today())
    times = records["time"]
    if end > times.max():
        raise NoData(f"The EIT catalogue ends on {times.max()}")
    months = times.astype("M8[M]")
    wanted = (months >= np.datetime64(start, "M")) & (months <= np.datetime64(end, "M"))
    images = {}
    for r in records[wanted & (times > np.datetime64(LISTS_END))]:
        time = r["time"].item()
        images[time] = _image(time, r["corners"].tolist() if r["kind"] == PARTIAL else None)
    if not images:
        raise NoData(f"The EIT catalogue has no images in {end:%Y-%m}")
    return list(images.values())


def _image(time: datetime, corners: list[int] | None) -> Window:
    # There are no exact exposure times, and a window cannot be empty.
    position = _position(corners, time) if corners else ()
    return Window(time, time + timedelta(milliseconds=1), *position, image=True)


@lru_cache(maxsize=1)
def _catalogue(_day: str) -> np.ndarray:
    """Every full and partial image. A 70 MB download."""
    records = np.frombuffer(fetch(CATALOGUE), RECORD)[1:]
    records = records[np.isin(records["kind"], (PARTIAL, FULL))]
    kept = [(n, RECORD[n]) for n in ("kind", "name", "corners")]
    out = np.empty(len(records), [("time", "M8[s]"), *kept])
    for name, _ in kept:
        out[name] = records[name]
    days, seconds = records["day"].astype("m8[D]"), records["second"].astype("m8[s]")
    out["time"] = np.datetime64("1995-01-01") + days + seconds
    return out


@lru_cache(maxsize=1)
def _corners(day: str) -> dict[bytes, list[int]]:
    """The corners of each file's images on the detector, for partial images."""
    records = _catalogue(day)
    records = records[records["kind"] == PARTIAL]
    return dict(zip(records["name"].tolist(), records["corners"].tolist()))


@lru_cache(maxsize=1)
def _rolls(_day: str) -> list[tuple[datetime, float]]:
    """When SOHO was turned, and its angle from then on."""
    lines = [line.split() for line in fetch(ROLLS).decode().splitlines() if line[:1].isdigit()]
    return [(datetime.fromisoformat(f"{day} {time}"), float(roll)) for day, time, roll in lines]


def _upside_down(time: datetime) -> bool:
    return [roll for since, roll in _rolls(today()) if since <= time][-1] == 180


def _position(corners: list[int], time: datetime) -> tuple[float, float, float, float]:
    """The centre and size of a partial image in arcsec."""
    left, right, bottom, top = corners
    x = (left + right) / 2 - CENTRE_X
    y = (bottom + top) / 2 - (CENTRE_Y_BEFORE if time < REPOINTED else CENTRE_Y)
    if _upside_down(time):
        x, y = -x, -y
    return tuple(ARCSEC * v for v in (x, y, right - left + 1, top - bottom + 1))
