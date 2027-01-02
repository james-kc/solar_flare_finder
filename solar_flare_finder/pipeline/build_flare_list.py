"""Build the flare list from NOAA, with positions from HEK or RHESSI where possible."""

import csv
import io
import json
import re
import tempfile
import urllib.parse
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta

import h5py
import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.time import Time
from sqlalchemy import delete, func, select
from sunpy.coordinates import HeliographicStonyhurst, Helioprojective, sun

from solar_flare_finder.instruments.rhessi import flare_positions
from solar_flare_finder.instruments.sources import fetch, listing
from solar_flare_finder.storage.models import Flare, Observation, ObservationWindow

GOES = "https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes"
REPORT = f"{GOES}/multi/l2/data/xrsf-l2-flrpt_science/csv/"
# shortcut: the satellite is fixed, change it when NOAA retires GOES-18
RECENT_SATELLITE = 18
RECENT = f"{GOES}/goes{RECENT_SATELLITE}/l2/data"
HEK = "https://www.lmsal.com/hek/her"
HEK_PAGE = 500
NO_END = timedelta(minutes=10)  # assumed time from peak to end when NOAA gives no end
GOES_EPOCH = datetime(2000, 1, 1, 12)

# Changing any of these means the observations must be worked out again.
MATCH_FIELDS = ("flare_start", "flare_peak", "flare_end", "hpc_x", "hpc_y")


def latest(folder: str, pattern: str) -> str:
    names = [n for n in listing(folder) if re.fullmatch(pattern, n)]
    if not names:
        raise RuntimeError(f"No file like {pattern} in {folder}")
    return folder + max(names)


def flare_row(id, start, peak, end, class_, flux, **extra) -> dict:
    return {
        "id": int(id),
        "flare_start": start,
        "flare_peak": peak,
        "flare_end": end,
        "class_": class_,
        "class_letter": class_[0],
        "class_mag": float(class_[1:]),
        "peak_flux": float(flux),
        "satellite": None,
        "noaa_ar": None,
        "hpc_x": None,
        "hpc_y": None,
        "position_source": None,
        "provisional": False,
    } | extra


def heliographic_to_arcsec(times: list, lon: list, lat: list) -> list[tuple[float, float]]:
    """Stonyhurst degrees to helioprojective arcsec, as seen from Earth."""
    if not times:
        return []
    b0 = sun.B0(times).rad
    radius = np.sin(sun.angular_radius(times).rad)  # solar radius in units of the distance
    lon, lat = np.radians(lon), np.radians(lat)
    towards = np.sin(lat) * np.sin(b0) + np.cos(lat) * np.cos(lon) * np.cos(b0)
    x = radius * np.cos(lat) * np.sin(lon)
    y = radius * (np.sin(lat) * np.cos(b0) - np.cos(lat) * np.cos(lon) * np.sin(b0))
    distance = 1 - radius * towards
    return [
        (float(a), float(b))
        for a, b in zip(*(np.degrees(np.arctan2(v, distance)) * 3600 for v in (x, y)))
    ]


def arcsec_to_heliographic(
    time: datetime, x: float, y: float, error_arcsec: float
) -> tuple[float, float, float] | None:
    """Helioprojective arcsec as seen from Earth to Stonyhurst degrees, with the error in degrees.

    None beyond the limb. Uses the Sun's tilt (B0), its apparent radius and its position angle,
    as sunpy does. The error is the radial one, which grows towards the limb as 1/sqrt(1 - r^2).
    """
    when = Time(time)
    radius = sun.angular_radius(when).arcsec
    r = np.hypot(x, y) / radius
    if r >= 1:
        return None
    frame = Helioprojective(obstime=when, observer="earth")
    coord = SkyCoord(x * u.arcsec, y * u.arcsec, frame=frame)
    hgs = coord.transform_to(HeliographicStonyhurst(obstime=when))
    error_deg = float(np.degrees(error_arcsec / radius) / np.sqrt(1 - r * r))
    return float(hgs.lon.deg), float(hgs.lat.deg), error_deg


def parse_report(text: str, since: datetime) -> list[dict]:
    """NOAA's merged flare report, 1995 to a few weeks ago."""

    def when(value):
        return datetime.fromisoformat(value) if value else None

    out, located = [], []
    for r in csv.DictReader(io.StringIO(text)):
        peak = when(r["time"])
        if peak < since or not r["flare_class"]:
            continue
        row = flare_row(
            r["flare_id"],
            when(r["start_time"]),
            peak,
            when(r["end_time"]),
            r["flare_class"],
            r["xrsb_irrad"],
            satellite=int(r["xrsb_irrad_source"].removeprefix("GOES-")),
            noaa_ar=int(float(r["active_region"])) if r["active_region"] else None,
        )
        swpc = r["flare_loc_swpc_hgs_lon"], r["flare_loc_swpc_hgs_lat"]
        xrs = r["flare_loc_xrs_hpc_x"], r["flare_loc_xrs_hpc_y"]
        if all(swpc):
            located.append((row, peak, *map(float, swpc)))
        elif all(xrs):
            row["hpc_x"], row["hpc_y"] = map(float, xrs)
            row["position_source"] = "XRS"
        out.append(row)

    rows, *coordinates = zip(*located) if located else ([], [], [], [])
    for row, (x, y) in zip(rows, heliographic_to_arcsec(*map(list, coordinates))):
        row |= {"hpc_x": x, "hpc_y": y, "position_source": "SWPC"}
    return out


def parse_recent(summary: bytes, locations: bytes, after: datetime) -> list[dict]:
    """The daily GOES files, which cover the days that the report does not yet."""

    def read(content, *names):
        with tempfile.NamedTemporaryFile() as file:
            file.write(content)
            file.flush()
            with h5py.File(file.name) as h5:
                return [h5[name][:] for name in names]

    ids, where = read(locations, "flare_id", "flloc_xy")
    position = {int(i): xy for i, xy in zip(ids, where) if (np.abs(xy) < 2000).all()}

    events = {}
    for id, status, time, class_, flux in zip(
        *read(summary, "flare_id", "status", "time", "flare_class", "xrsb_flux")
    ):
        events.setdefault(int(id), {})[status.decode()] = (float(time), class_.decode(), flux)

    out = []
    for id, event in events.items():
        if not {"EVENT_START", "EVENT_PEAK"} <= event.keys() or not event["EVENT_PEAK"][1]:
            continue
        start, peak, end = (
            GOES_EPOCH + timedelta(seconds=event[k][0]) if k in event else None
            for k in ("EVENT_START", "EVENT_PEAK", "EVENT_END")
        )
        if peak <= after:
            continue
        row = flare_row(
            id,
            start,
            peak,
            end,
            *event["EVENT_PEAK"][1:],
            satellite=RECENT_SATELLITE,
            provisional=True,
        )
        if id in position:
            row["hpc_x"], row["hpc_y"] = map(float, position[id])
            row["position_source"] = "XRS"
        out.append(row)
    return out


def hek_positions(start: datetime, end: datetime) -> list[tuple[datetime, float, float]]:
    """(peak time, x, y) for each flare, located by LMSAL from EUV images."""
    out, page = [], 1
    while True:
        query = {
            "cosec": 2,
            "cmd": "search",
            "type": "column",
            "event_type": "fl",
            "event_starttime": start.isoformat(),
            "event_endtime": end.isoformat(),
            "event_coordsys": "helioprojective",
            "x1": -1200,
            "x2": 1200,
            "y1": -1200,
            "y2": 1200,
            "param0": "frm_name",
            "op0": "=",
            "value0": "SSW Latest Events",
            "return": "event_peaktime,hpc_x,hpc_y",
            "result_limit": HEK_PAGE,
            "page": page,
        }
        reply = json.loads(fetch(f"{HEK}?{urllib.parse.urlencode(query)}"))
        for e in reply["result"]:
            x, y = float(e["hpc_x"]), float(e["hpc_y"])
            if (x, y) != (0, 0):  # how HEK writes an unknown position
                out.append((datetime.fromisoformat(e["event_peaktime"]), x, y))
        if not reply.get("overmax"):
            return out
        page += 1


def last_moment(flare: Flare) -> datetime:
    return flare.flare_end or flare.flare_peak + NO_END


def find_position(positions: list, flare: Flare):
    """The HEK or RHESSI entry that peaks during the flare, closest to its peak.

    NOAA's reprocessed peak can be several minutes from the one they recorded.
    """
    during = [p for p in positions if flare.flare_start <= p[0] <= last_moment(flare)]
    return min(during, key=lambda p: abs(p[0] - flare.flare_peak), default=None)


def move(session, flare: Flare, x: float, y: float, source: str) -> bool:
    """Give a flare this position. Returns whether it changed, which clears its results."""
    changed = (flare.hpc_x, flare.hpc_y) != (x, y)
    flare.hpc_x, flare.hpc_y, flare.position_source = x, y, source
    if changed:
        forget_observations(session, flare.id)
    return changed


def update_positions(session, start: datetime, end: datetime) -> int:
    """Use HEK positions, which are the most accurate, for flares in start -> end."""
    changed = 0
    month = start.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while month < end:
        after = (month + timedelta(days=32)).replace(day=1)
        flares = session.scalars(
            select(Flare).where(
                Flare.flare_peak.between(max(month, start), end), Flare.flare_peak < after
            )
        ).all()
        positions = hek_positions(month, after) if flares else []
        for flare in flares:
            found = find_position(positions, flare)
            changed += bool(found) and move(session, flare, *found[1:], "HEK")
        session.commit()
        month = after
    return changed


def update_rhessi_positions(session) -> int:
    """Use RHESSI positions for flares that have none, or only the approximate one from XRS."""
    positions = flare_positions()
    peaks = [p[0] for p in positions]
    replaceable = Flare.position_source.is_(None) | Flare.position_source.in_(["XRS", "RHESSI"])
    changed = 0
    for flare in session.scalars(select(Flare).where(replaceable)).all():
        # Looking through the whole list for every flare would take hours.
        first, last = bisect_left(peaks, flare.flare_start), bisect_right(peaks, last_moment(flare))
        found = find_position(positions[first:last], flare)
        changed += bool(found) and move(session, flare, *found[1:], "RHESSI")
    session.commit()
    return changed


def forget_observations(session, flare_id: int) -> None:
    """Clear a flare's results, so the next update works them out again."""
    for table in (Observation, ObservationWindow):
        old = delete(table).where(table.flare_id == flare_id)
        # Otherwise each delete looks through every loaded flare.
        session.execute(old, execution_options={"synchronize_session": False})


def save_flares(session, rows: list[dict], start: datetime, end: datetime) -> None:
    """Make the flares between start and end match rows."""
    stored = {f.id: f for f in session.scalars(select(Flare))}
    existing = {id: f for id, f in stored.items() if start <= f.flare_peak <= end}
    if len(rows) < 0.9 * len(existing):
        raise RuntimeError(f"Refusing to replace {len(existing)} flares with only {len(rows)}")

    for row in rows:
        flare = stored.get(row["id"])
        existing.pop(row["id"], None)
        if flare is None:
            session.add(Flare(**row))
            continue
        # NOAA's rows never have these. Only SWPC is preferred to RHESSI.
        if flare.position_source == "HEK" or (
            flare.position_source == "RHESSI" and row["position_source"] != "SWPC"
        ):
            row = row | {k: getattr(flare, k) for k in ("hpc_x", "hpc_y", "position_source")}
        if any(getattr(flare, k) != row[k] for k in MATCH_FIELDS):
            forget_observations(session, flare.id)
        for key, value in row.items():
            setattr(flare, key, value)
    for flare in existing.values():  # no longer in NOAA's list
        session.delete(flare)
    session.commit()


def build_flare_list(session, since: datetime = datetime(1995, 1, 1)) -> int:
    """Bring the flare list up to date. Returns the number of flares stored."""
    report = parse_report(
        fetch(latest(REPORT, r"sci_xrsf-l2-flrpt_geo_s\d+_e\d+_v[\d-]+\.csv")).decode(), since
    )
    report_end = max(r["flare_peak"] for r in report)
    save_flares(session, report, since, report_end)

    recent = parse_recent(
        *(
            fetch(latest(f"{RECENT}/xrsf-l2-{kind}_science/", rf"sci_xrsf-l2-{kind}_.*\.nc"))
            for kind in ("flsum", "flloc")
        ),
        after=report_end,
    )
    save_flares(session, recent, report_end + timedelta(seconds=1), datetime.max)
    return session.scalar(select(func.count()).select_from(Flare))
