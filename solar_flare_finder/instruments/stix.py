"""Solar Orbiter's STIX, from the STIX team's science flare list on GitHub.

The list says which flares STIX detected. It does not say when STIX was watching, so STIX
gives no share of a flare. Licence: BSD 3-Clause (see the repository's LICENSE).
"""

import bisect
import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

from solar_flare_finder.core import InstrumentSpec

from .base import Instrument, NoData
from .sources import fetch, today

REPOSITORY = "hayesla/stix_flarelist_science"
API = f"https://api.github.com/repos/{REPOSITORY}/contents/"
RAW = f"https://raw.githubusercontent.com/{REPOSITORY}/main/"
# The name changes with each version. The two dates are the first and last day of the list.
NAME = re.compile(r"STIX_flarelist_w_locations_(\d{8})_(\d{8})_version(\d+)_python\.csv")
# Light travel time across one astronomical unit, in seconds.
AU_SECONDS = 499.0047838
# shortcut: Earth is taken to be 1 AU from the Sun, which is up to 8 s out. The real distance
# changed 6 of 5,626 matches, so the ephemeris is not worth its dependency. Upgrade if that changes.
MAX_GAP = timedelta(days=14)
"""Longest gap between list rows that Solar Orbiter's position is interpolated across.

Measured by leaving rows out of the real list: the error was at most 0.43 degrees for gaps of 7
to 14 days. The 14 to 17 day gaps, the longest in the list, had up to 1.0 degree. Longer gaps
stay unknown.
"""


@dataclass(frozen=True)
class Detection:
    """One row of the list. Every column is kept, so that later work can use the positions."""

    peak: datetime
    """Peak as seen from Earth: the list's time plus the light travel time from the spacecraft."""
    peak_at_spacecraft: datetime
    """Peak as the list gives it, which is the time Solar Orbiter saw it."""
    visible_from_earth: bool | None
    """None when the list could not say (the imaging failed), so it is not known either way."""
    solo_lon: float
    solo_lat: float
    solo_au: float
    """Where Solar Orbiter was: Stonyhurst longitude and latitude (degrees), and AU from the Sun."""
    hgs_lon: float | None
    hgs_lat: float | None
    """Where the flare was, in Stonyhurst coordinates. None when the imaging failed."""
    hpc_earth: tuple[float, float] | None
    """Helioprojective X and Y (arcsec) as seen from Earth. None unless visible from Earth."""
    hpc_solo: tuple[float, float] | None
    """Helioprojective X and Y (arcsec) as seen from Solar Orbiter. None when the imaging failed."""


class STIX(Instrument):
    spec = InstrumentSpec(
        # The first STIX flare seen, 7 June 2020, during commissioning (ESA). Before that, not
        # operating. Between then and the list's first day (14 February 2021) results are unknown.
        "STIX",
        "Solar Orbiter",
        datetime(2020, 6, 7),
        None,
        detections_only=True,
    )

    def windows(self, start, end):
        """No coverage: the list gives detections only."""
        return []

    def covered_until(self) -> datetime:
        """The day after the newest list's last day."""
        return _newest()[2]

    def detections(self, start: datetime, end: datetime) -> tuple[list[Detection], datetime]:
        """Every row with a peak from start to end, and the last day the newest list covers."""
        rows, times, covered = _newest()
        a, b = bisect.bisect_left(times, start), bisect.bisect_right(times, end)
        return rows[a:b], covered

    def spacecraft(self, when: datetime) -> tuple[float, float] | None:
        """Where Solar Orbiter was (Stonyhurst longitude and latitude), interpolated between rows.

        None before the first row, after the last (no extrapolation), or across a gap longer than
        MAX_GAP. Longitude goes the short way round, so it wraps at 180 degrees.
        """
        rows, times, _ = _newest()
        if not times or not times[0] <= when <= times[-1]:
            return None
        k = bisect.bisect_right(times, when)
        if k == len(times):  # exactly the last row
            return rows[-1].solo_lon, rows[-1].solo_lat
        before, after = rows[k - 1], rows[k]
        gap = times[k] - times[k - 1]
        if gap > MAX_GAP:
            return None
        w = (when - times[k - 1]) / gap
        lon = before.solo_lon + w * ((after.solo_lon - before.solo_lon + 180) % 360 - 180)
        return (lon + 180) % 360 - 180, before.solo_lat + w * (after.solo_lat - before.solo_lat)


def _num(text: str) -> float | None:
    return float(text) if text.strip() else None


def _pair(x: str, y: str) -> tuple[float, float] | None:
    return (float(x), float(y)) if x.strip() and y.strip() else None


def parse_list(text: str) -> list[Detection]:
    """Read the rows of the list. Times from the spacecraft get the light travel time added."""
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        at_craft = datetime.fromisoformat(row["peak_UTC"])
        # Earth is further from the Sun than Solar Orbiter when this is positive, so Earth sees
        # the flare later. EAR_TDEL is not used: it is the distance between the two spacecraft.
        solo_au = float(row["solo_position_AU_distance"])
        delay = timedelta(seconds=(1.0 - solo_au) * AU_SECONDS)
        visible = {"True": True, "False": False}.get(row["visible_from_earth"])
        out.append(
            Detection(
                peak=at_craft + delay,
                peak_at_spacecraft=at_craft,
                visible_from_earth=visible,
                solo_lon=float(row["solo_position_lon"]),
                solo_lat=float(row["solo_position_lat"]),
                solo_au=solo_au,
                hgs_lon=_num(row["hgs_lon"]),
                hgs_lat=_num(row["hgs_lat"]),
                hpc_earth=_pair(row["hpc_x_earth"], row["hpc_y_earth"]),
                hpc_solo=_pair(row["hpc_x_solo"], row["hpc_y_solo"]),
            )
        )
    out.sort(key=lambda d: d.peak)
    return out


@lru_cache(maxsize=1)
def _names(_day: str) -> tuple[str, ...]:
    """Every list in the repository's top folder. Looked at once a day, as for other listings."""
    return tuple(m.group(0) for m in NAME.finditer(fetch(API).decode("utf-8", "replace")))


@lru_cache(maxsize=1)
def _load(name: str) -> tuple[list[Detection], list[datetime], datetime]:
    """The rows, their peaks for searching, and the last day covered. Not loaded again per day."""
    rows = parse_list(fetch(RAW + name).decode("utf-8"))
    last = datetime.strptime(NAME.fullmatch(name)[2], "%Y%m%d") + timedelta(days=1)
    return rows, [d.peak for d in rows], last


def _newest():
    names = _names(today())
    if not names:
        raise NoData(f"No STIX flare list in {REPOSITORY}")
    # The latest last day wins, then the higher version.
    newest = max(names, key=lambda n: (NAME.fullmatch(n)[2], int(NAME.fullmatch(n)[3])))
    return _load(newest)
