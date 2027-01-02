"""Readers for archives that serve more than one instrument."""

import json
import logging
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import lru_cache
from http.client import HTTPException

import numpy as np
from scipy.io import readsav

from solar_flare_finder.core import Slit, Window
from solar_flare_finder.core.utils import now

from .base import NoData, days

log = logging.getLogger(__name__)

ATTEMPTS = 3
# So that an archive can get in touch.
USER_AGENT = "solar-flare-finder (+https://github.com/james-kc/solar_flare_finder)"


# Seconds to wait after a server's reply in a long load. No archive here publishes a limit, so
# these keep each one below six requests a minute, and LMSAL and LASP below one. LASP refused
# a load (429) that waited 10 seconds.
PAUSE = 10
LONGER_PAUSES = {"www.lmsal.com": 60, "lasp.colorado.edu": 60}


REFUSED = (403, 429)
# After the usual attempts fail in a long load, wait for the server to come back.
HOURLY = [3600] * 3


class ServerError(Exception):
    """A server could not be reached, or had an error of its own."""

    def __init__(self, server: str, reason):
        super().__init__(f"{server}: {reason}")
        self.server = server


class ServerStopped(ServerError):
    """A long load no longer uses this server, because it refused or kept failing."""


class Pace:
    """Keeps a long load gentle on each server, and remembers which ones to leave alone."""

    def __init__(self):
        self.started = time.monotonic()  # the first request waits too, in case of a quick restart
        self.replied = {}
        self.stopped = {}  # the reason for each server
        self.doubtful = set()  # servers that stayed down, until another day of flares works
        self.answered = set()  # servers that answered during the current day of flares

    def wait(self, server: str) -> None:
        if server in self.stopped:
            raise ServerStopped(server, self.stopped[server])
        ready = self.replied.get(server, self.started) + LONGER_PAUSES.get(server, PAUSE)
        time.sleep(max(0, ready - time.monotonic()))

    def good_day(self) -> None:
        self.doubtful -= self.answered

    def stop(self, server: str, reason) -> ServerStopped:
        self.stopped[server] = str(reason)
        return ServerStopped(server, reason)

    def still_down(self, server: str, reason) -> ServerError:
        """The first time can be one bad file, so only the next day of flares stops the server."""
        if server in self.doubtful:
            return self.stop(server, f"still down after {len(HOURLY)} hourly attempts, {reason}")
        self.doubtful.add(server)
        return ServerError(server, reason)


_pace: Pace | None = None


@contextmanager
def slowly():
    """Every download inside this waits between requests to the same server."""
    global _pace
    _pace = Pace()
    try:
        yield _pace
    finally:
        _pace = None


def fetch(url: str, attempts: int = ATTEMPTS, timeout: float = 120) -> bytes:
    """Download a URL. Raises NoData if it does not exist."""
    server = urllib.parse.urlsplit(url).hostname
    retries = [5 * attempt for attempt in range(1, attempts)]  # seconds before each one
    if _pace and server not in _pace.doubtful:
        retries += HOURLY
    for retry in (*retries, None):
        if _pace:
            _pace.wait(server)
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                content = response.read()
            if _pace:
                _pace.answered.add(server)
            return content
        except (OSError, HTTPException) as error:
            code = getattr(error, "code", 500)  # it has none if there was no whole reply
            if code == 404:
                if _pace:
                    _pace.answered.add(server)
                raise NoData(url) from error
            if _pace and code in REFUSED:
                raise _pace.stop(server, error) from error
            if code < 500:
                raise
            if retry is None:
                failure = _pace.still_down(server, error) if _pace else ServerError(server, error)
                raise failure from error
            if retry in HOURLY:
                log.warning("%s: %s. Trying again in an hour", server, error)
        finally:
            if _pace:
                _pace.replied[server] = time.monotonic()
        time.sleep(retry)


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
    # Not UTF-8, which matters for observers' notes with an Å in them.
    reply = json.loads(fetch(f"{HCR}?{urllib.parse.urlencode(query)}").decode("latin-1"))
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
            slit = hcr_slit(e, instrument, start, end) if instrument in SLIT_INSTRUMENTS else None
            out.append(Window(start, end, *map(float, position), slit=slit))
    return out


# The raster's own size, which for IRIS is smaller than xFov, the area used for observed.
SLIT_INSTRUMENTS = ("IRIS", "EIS")
STUDY = re.compile(r"STUD_ACR:\s*(\S+)")
NARROW_SLIT = 2  # arcsec: an EIS slit this wide or narrower, for one raster, is a sit-and-stare


def _agreed(values) -> str | None:
    """The one value that every item gives, or None if none or several differ."""
    found = {v for v in values if v not in (None, "")}
    return found.pop() if len(found) == 1 else None


def _names(text: str | None) -> str | None:
    """A comma-separated list, such as IRIS's "'C II 1335,O IV 1401'", tidied for display."""
    names = [n.strip().strip("'\"").strip() for n in (text or "").split(",")]
    return ", ".join(n for n in names if n) or None


def hcr_slit(e: dict, instrument: str, start: datetime, end: datetime) -> Slit:
    """A raster's size and details. Anything the record does not give stays None."""
    width = float(e["xFov"] if e.get("raster_fovx") is None else e["raster_fovx"])
    height = float(e["yFov"] if e.get("raster_fovy") is None else e["raster_fovy"])
    groups = e.get("groups") or []
    study = STUDY.search(e.get("descriptions") or "")
    rasters = _agreed(g.get("numrasters") for g in groups)
    count = int(rasters) if rasters else None

    if instrument == "IRIS":
        raster = next((g for g in groups if g.get("group_name") == "Raster"), {})
        planned = [raster.get("cadence_avg_asrun"), raster.get("cadence_avg_planned")]
        seconds = next((v for v in planned if v not in (None, "")), None)
        lines = _names(e.get("spectral_window_names"))
        mode = "sit_and_stare" if width == 0 else "raster"
    else:  # EIS
        wavelengths = dict.fromkeys(g["wave_string"] for g in groups if g.get("wave_string"))
        lines = ", ".join(wavelengths) or None
        if width == 0 or (count == 1 and width <= NARROW_SLIT):
            mode = "sit_and_stare"
        elif count is not None and count >= 2:
            mode = "raster"
        else:  # one raster wider than a narrow slit: the record cannot tell
            mode = None
        # The observation's length divided by its rasters. A sit-and-stare has no such time.
        seconds = (
            None if mode == "sit_and_stare" or not count else (end - start).total_seconds() / count
        )

    return Slit(
        width=width,
        height=height,
        mode=mode,
        seconds=float(seconds) if seconds else None,
        lines=lines,
        study=study[1] if study else None,
        url=e.get("parentUrl") or None,
    )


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
