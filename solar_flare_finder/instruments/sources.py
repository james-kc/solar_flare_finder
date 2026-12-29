"""Readers for archives that serve more than one instrument."""

import json
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np
from scipy.io import readsav

from solar_flare_finder.core import Window
from solar_flare_finder.core.utils import now

from .base import NoData, days

ATTEMPTS = 3


def fetch(url: str, attempts: int = ATTEMPTS, timeout: float = 120) -> bytes:
    """Download a URL. Raises NoData if it does not exist."""
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise NoData(url) from error
            if error.code < 500 or attempt == attempts:
                raise
        except OSError:
            if attempt == attempts:
                raise
        time.sleep(5 * attempt)


# Part of each cache key, so that a long-running process still sees new files.
def today() -> str:
    return now().strftime("%Y%m%d")


@lru_cache(maxsize=32)
def _listing(url: str, _day: str, **options) -> list[str]:
    return sorted(
        set(re.findall(r'href="([^"?/]+)"', fetch(url, **options).decode("utf-8", "replace")))
    )


def listing(url: str, **options) -> list[str]:
    """File names in a web directory."""
    return _listing(url, today(), **options)


def read_idl(content: bytes) -> np.ndarray:
    """The rows of an IDL save file, such as a .geny catalogue."""
    with tempfile.NamedTemporaryFile() as file:  # readsav only accepts a file name
        file.write(content)
        file.flush()
        return next(iter(readsav(file.name).values()))


def flag_runs(times, *flags: np.ndarray, step: float):
    """Split regular samples into runs where the flags do not change.

    Yields (start, end, *flags). Times are seconds; a gap also ends a run.
    """
    times = np.asarray(times, dtype=float)
    changed = np.diff(times) > 1.5 * step
    for flag in flags:
        changed |= np.diff(flag.astype(int)) != 0
    edges = [0, *(np.flatnonzero(changed) + 1), len(times)]
    for a, b in zip(edges, edges[1:]):
        yield (times[a], times[b - 1] + step, *(bool(f[a]) for f in flags))


#####################################
# HELIOPHYSICS COVERAGE REGISTRY    #
#####################################

HCR = "https://www.lmsal.com/hek/hcr"
# The registry holds a few records that claim to last for months.
MAX_OBSERVATION = timedelta(days=1)
# Recent observations are added late, so an empty result is not proof of absence.
SETTLED = timedelta(days=30)


@lru_cache(maxsize=2)
def _hcr_month(instrument: str, month: datetime, _day: str) -> list[Window]:
    after = (month + timedelta(days=32)).replace(day=1)
    limit = 10000
    query = {
        "cmd": "search-events-corr",
        "outputformat": "json",
        "instrument": instrument,
        "startTime": f"{month:%Y-%m-%dT%H:%M}",
        "stopTime": f"{after:%Y-%m-%dT%H:%M}",
        "limit": limit,
    }
    reply = json.loads(fetch(f"{HCR}?{urllib.parse.urlencode(query)}"))
    if "Events" not in reply:
        raise RuntimeError(f"HCR error for {instrument}: {str(reply)[:200]}")
    if len(reply["Events"]) >= limit:
        raise RuntimeError(f"HCR returned a truncated list for {instrument} {month:%Y-%m}")
    return parse_hcr(reply["Events"], instrument)


def parse_hcr(events: list[dict], instrument: str) -> list[Window]:
    out = []
    for e in events:
        if e["instrument"] != instrument:  # it ignores filters that it does not understand
            raise RuntimeError(f"HCR returned {e['instrument']} instead of {instrument}")
        start, end = (datetime.fromisoformat(e[k]) for k in ("startTime", "stopTime"))
        position = [e.get(k) for k in ("xCen", "yCen", "xFov", "yFov")]
        if start < end <= start + MAX_OBSERVATION and None not in position:
            out.append(Window(start, end, *map(float, position)))
    return out


def hcr_windows(instrument: str, start: datetime, end: datetime) -> list[Window]:
    out = []
    for month in sorted({d.replace(day=1) for d in days(start, end)}):
        out += _hcr_month(instrument, month, today())
    if end > now() - SETTLED and not any(w.start >= end for w in out):
        raise NoData(f"{instrument} is not in HCR up to {end} yet")
    return out


#####################################
# HINODE DAILY IMAGE CATALOGUES     #
#####################################

HINODE = "https://sohoftp.nascom.nasa.gov/sdb/hinode"


@lru_cache(maxsize=2)
def _hinode_day(name: str, day: datetime) -> list[Window]:
    # The sirius list comes first: it has more days, and the other one can have
    # placeholder pointing for the latest days.
    for folder in (f"{name}_genxcat_sirius", f"{name}_genxcat"):
        url = f"{HINODE}/{name}/{folder}/"
        files = [n for n in listing(url) if n.startswith(f"{name}{day:%Y%m%d}_")]
        if files:
            return [w for file in files for w in parse_hinode(fetch(url + file))]
    raise NoData(f"No {name} catalogue for {day:%Y-%m-%d}")


def parse_hinode(content: bytes) -> list[Window]:
    """Read a .geny catalogue, which has one row per image."""
    rows = read_idl(content)
    fields = {name.lower(): name for name in rows.dtype.names}
    out = []
    for row in rows:
        if "ec_imty_" in fields and row[fields["ec_imty_"]].strip() == b"dark":
            continue
        start = datetime.fromisoformat(row[fields["date_obs"]].decode())
        # Never zero, so that a very short exposure still counts.
        exposure = timedelta(seconds=max(float(row[fields["exptime"]]), 0.001))
        position = [float(row[fields[k]]) for k in ("xcen", "ycen", "fovx", "fovy")]
        # SOT/SP rows are single slit positions with no width. HCR has the whole scans.
        if np.isfinite(position).all() and min(position[2:]) > 0:
            out.append(Window(start, start + exposure, *position, image=True))
    return out


def hinode_windows(name: str, start: datetime, end: datetime) -> list[Window]:
    return [w for day in days(start, end) for w in _hinode_day(name, day)]
