"""Download the measurements that are drawn on a flare's page."""

import gzip
import io
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import h5py
import numpy as np
from astropy.io import fits
from sqlalchemy.dialects.sqlite import insert

from solar_flare_finder.core.utils import now
from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.instruments.base import NoData, days
from solar_flare_finder.instruments.rhessi import download_day, read_observing_summary
from solar_flare_finder.instruments.sources import fetch, listing
from solar_flare_finder.storage.models import Flare, LightCurve

from .build_flare_list import GOES, NO_END

log = logging.getLogger(__name__)

OLD_GOES = "https://www.ncei.noaa.gov/data/goes-space-environment-monitor/access/science/xrs"
EVE = "https://lasp.colorado.edu/eve/data_access/eve_data/products/level1/esp"
POINTS = 1000  # per curve
QUICK = {"attempts": 1, "timeout": 30}  # someone is waiting for the page
LATE = timedelta(days=90)  # data can still appear for flares newer than this
RHESSI_BAND = 3  # 25-50 keV

# Source, name, unit and shortest averaging time in seconds. 260 Å is noisy below 5 s.
SERIES = (
    ("GOES", "GOES 1–8 Å", "W/m²", 0),
    ("GOES", "GOES 0.5–4 Å", "W/m²", 0),
    ("RHESSI", "RHESSI 25–50 keV", "counts/s", 0),
    ("EVE", "EVE 1–70 Å", "W/m²", 0),
    ("EVE", "EVE 260 Å", "W/m²", 5),
)


def get_file(folder: str, pattern: str) -> bytes:
    names = [n for n in listing(folder, **QUICK) if re.fullmatch(pattern, n)]
    if not names:
        raise NoData(f"No file like {pattern} in {folder}")
    return fetch(folder + max(names), **QUICK)


# Each reader returns (first time, [(seconds, values), ...]) for one day,
# with one pair for each of its series and without the flagged samples.


def goes_day(day: datetime, satellite: int):
    if satellite < 16:
        base, fast = f"{OLD_GOES}/goes{satellite:02}", "gxrs-l2-irrad"
    else:
        base, fast = f"{GOES}/goes{satellite}/l2/data", "xrsf-l2-flx1s"
    # GOES-8 and 9 only have one-minute averages before March 2001.
    for product in (fast, "xrsf-l2-avg1m"):
        try:
            content = get_file(
                f"{base}/{product}_science/{day:%Y/%m}/",
                rf"sci_{product}_g\d+_d{day:%Y%m%d}_.*\.nc",
            )
            return parse_goes(content)
        except NoData:
            if product != fast:
                raise


def parse_goes(content: bytes):
    with h5py.File(io.BytesIO(content)) as h5:
        time = h5["time"]
        units = time.attrs["units"]
        units = units.decode() if isinstance(units, bytes) else units
        # The epoch differs between products: "seconds since 1970-01-01 00:00:00.0 UTC"
        epoch = datetime.fromisoformat(units.removeprefix("seconds since ")[:19])
        out = []
        for channel in "ba":
            prefix = f"xrs{channel}" if f"xrs{channel}_flux" in h5 else channel
            flux = h5[f"{prefix}_flux"][:]
            flags = h5[f"{prefix}_flags" if f"{prefix}_flags" in h5 else f"{prefix}_flag"][:]
            good = (flags == 0) & (flux > 0)
            out.append((time[:][good], flux[good]))
    return epoch, out


def rhessi_day(day: datetime):
    first, step, observing, counts = read_observing_summary(download_day(day, **QUICK))
    # Counts are stored as a four-bit exponent and a four-bit fraction.
    exponent, fraction = np.divmod(counts[:, RHESSI_BAND].astype(int), 16)
    rate = (fraction + 16) * 2**exponent - 16
    return first, [((np.arange(len(rate)) * step)[observing], rate[observing])]


def eve_day(day: datetime):
    return day, parse_eve(get_file(f"{EVE}/{day:%Y}/", rf"esp_L1_{day:%Y%j}_\d+\.fit\.gz"))


def parse_eve(content: bytes):
    with fits.open(io.BytesIO(gzip.decompress(content))) as hdus:
        data = hdus[1].data
        out = []
        for column in ("QD", "CH_26"):
            good = (data["L1C_FLAGS"] == 0) & (data[column] > 0)
            out.append((data["SOD"][good], data[column][good]))
        return out


def thin(seconds: np.ndarray, values: np.ndarray, width: float) -> tuple[list, list]:
    """Average into steps of width seconds, with a None wherever there is a gap."""
    if len(seconds) < 2:
        return [], []
    width = max(width, float(np.median(np.diff(seconds))))
    _, step = np.unique(seconds // width, return_inverse=True)
    size = np.bincount(step)
    times, out = [], []
    for t, v in zip(np.bincount(step, seconds) / size, np.bincount(step, values) / size):
        if times and t - times[-1] > 2.5 * width:
            times.append(round((t + times[-1]) / 2, 1))
            out.append(None)
        times.append(round(float(t), 1))
        out.append(float(f"{v:.7g}"))
    return times, out


def time_range(flare: Flare) -> tuple[datetime, datetime]:
    """The flare with some time on each side."""
    end = flare.flare_end or flare.flare_peak + NO_END
    margin = max(timedelta(minutes=2), (end - flare.flare_start) / 10)
    return flare.flare_start - margin, end + margin


def read(read_day, start: datetime, end: datetime) -> list:
    """Join the days that a flare covers. Seconds are counted from start."""
    found, missing = [], None
    for day in days(start, end):
        try:
            epoch, curves = read_day(day)
        except NoData as error:
            missing = error
            continue
        offset = (epoch - start).total_seconds()
        found.append([(np.asarray(t, float) + offset, np.asarray(v, float)) for t, v in curves])
    if not found:
        raise missing
    length = (end - start).total_seconds()
    out = []
    for parts in zip(*found):
        seconds, values = map(np.concatenate, zip(*parts))
        inside = (seconds >= 0) & (seconds <= length)
        out.append((seconds[inside], values[inside]))
    return out


def download(flare: Flare) -> tuple[dict, datetime | None]:
    """The light curves, and when to look again (None if they are final)."""
    start, end = time_range(flare)
    satellite = flare.satellite
    rhessi, eve = INSTRUMENTS["RHESSI"].spec, INSTRUMENTS["MEGSA"].spec
    jobs, problems = {}, {}
    if satellite:
        jobs["GOES"] = lambda day: goes_day(day, satellite)
    else:
        problems["GOES"] = "no satellite recorded"
    if rhessi.operational_start <= start and end <= rhessi.operational_end:
        jobs["RHESSI"] = rhessi_day
    else:
        problems["RHESSI"] = "not operating"
    if start >= eve.operational_start:
        jobs["EVE"] = eve_day
    else:
        problems["EVE"] = "not operating"

    curves, expires = {}, None
    recent = end > now() - LATE
    with ThreadPoolExecutor(len(SERIES)) as pool:
        futures = {name: pool.submit(read, job, start, end) for name, job in jobs.items()}
    for name, future in futures.items():
        try:
            curves[name] = iter(future.result())
        except NoData:
            problems[name] = "not published yet" if recent else "no data"
        except Exception:  # one broken source must not hide the others
            log.exception("%s light curve for flare %s failed", name, flare.id)
            problems[name] = "download failed"
            expires = now() + timedelta(minutes=10)
    if recent and expires is None:
        expires = now() + timedelta(days=1)

    width = (end - start).total_seconds() / POINTS
    series = []
    for source, name, unit, shortest in SERIES:
        seconds, values = [], []
        if source in curves:
            seconds, values = thin(*next(curves[source]), max(width, shortest))
        problem = None if seconds else problems.get(source, "no data during this flare")
        series.append(
            {"name": name, "unit": unit, "problem": problem, "seconds": seconds, "values": values}
        )
    data = {"flare_id": flare.id, "start": start.isoformat(), "end": end.isoformat()}
    return data | {"series": series}, expires


def stored(session, flare: Flare) -> str | None:
    """The saved light curves as JSON, unless they are out of date."""
    saved = session.get(LightCurve, flare.id)
    if not saved or (saved.expires and saved.expires < now()):
        return None
    # NOAA can change a flare's times.
    start, end = (t.isoformat() for t in time_range(flare))
    known = json.loads(saved.data)
    return saved.data if (known["start"], known["end"]) == (start, end) else None


# shortcut: nothing is ever removed, at about 100 KB a flare. Clear the oldest if space runs low
def save(session, flare: Flare) -> str:
    data, expires = download(flare)
    row = {"data": json.dumps(data, ensure_ascii=False), "expires": expires}
    # Two visitors can finish the same flare at the same time.
    session.execute(
        insert(LightCurve)
        .values(flare_id=flare.id, **row)
        .on_conflict_do_update(index_elements=["flare_id"], set_=row)
    )
    session.commit()
    return row["data"]
