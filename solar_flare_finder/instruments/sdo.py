"""AIA and HMI, which see the full Sun. JSOC lists every image with its quality."""

import json
import urllib.parse
from datetime import datetime, timedelta

import numpy as np
from astropy.time import Time

from solar_flare_finder.core import InstrumentSpec, Window
from solar_flare_finder.core.utils import now

from .base import Instrument, NoData
from .sources import SETTLED, fetch, flag_runs

JSOC = "http://jsoc.stanford.edu/cgi-bin/ajax/jsoc_info"
# Some images are always missing, so the list may end a little before the period does.
SLACK = timedelta(minutes=10)

# Bits of QUALITY that mean there is no usable image of the Sun, from quallev1.h and QUALITY.txt
# in http://jsoc.stanford.edu/doc/data/hmi/Quality_Bits/. The two series use different bits.
AIA_BAD = (
    0x80000000  # no image
    | 0x01000000  # occulted
    | 0x00040000  # calibration
    | 0x00010000  # dark
    | 0x0000F000  # safe mode, no Sun, eclipse, not in science mode
    | 0x00000800  # over a quarter of the image missing
)
HMI_BAD = 0x80000000 | 0x00000200  # no image, eclipse


class AIA(Instrument):
    """Checks one 193 Å image a minute. The other EUV channels run alongside it."""

    spec = InstrumentSpec("AIA", "SDO", datetime(2010, 5, 13), None)

    def windows(self, start, end):
        reply = _query("aia.lev1_euv_12s", start, end, "@1m][193]")
        times, quality = parse_jsoc(reply, "%Y-%m-%dT%H:%M:%SZ", "utc")
        return _windows(times, quality & AIA_BAD == 0, 60, end)


class HMI(Instrument):
    """Checks the magnetograms, which are made every 45 seconds."""

    spec = InstrumentSpec("HMI", "SDO", datetime(2010, 4, 30), None)

    def windows(self, start, end):
        reply = _query("hmi.M_45s", start, end, "]")
        times, quality = parse_jsoc(reply, "%Y.%m.%d_%H:%M:%S_TAI", "tai")
        return _windows(times, quality & HMI_BAD == 0, 45, end)


def _query(series: str, start: datetime, end: datetime, rest: str) -> dict:
    seconds = int((end - start).total_seconds())
    query = {
        "op": "rs_list",
        "ds": f"{series}[{start:%Y-%m-%dT%H:%M:%SZ}/{seconds}s{rest}",
        "key": "T_REC,QUALITY",
    }
    return json.loads(fetch(f"{JSOC}?{urllib.parse.urlencode(query)}"))


def parse_jsoc(reply: dict, time_format: str, scale: str) -> tuple[list[datetime], np.ndarray]:
    """The UTC time and quality of each image."""
    if reply["status"] != 0:
        raise RuntimeError(f"JSOC error: {str(reply)[:200]}")
    if not reply["count"]:
        return [], np.array([], dtype=int)
    columns = {k["name"]: k["values"] for k in reply["keywords"]}
    times = Time.strptime(columns["T_REC"], time_format, scale=scale).utc.to_datetime()
    return list(times), np.array([int(q, 16) for q in columns["QUALITY"]])


def _windows(times: list, good: np.ndarray, step: float, end: datetime) -> list[Window]:
    # An old gap is a real one, but recent images may just not be published yet.
    if end > now() - SETTLED and (not times or times[-1] < end - SLACK):
        raise NoData(f"JSOC has no images up to {end} yet")
    if not times:
        return []
    seconds = [(t - times[0]).total_seconds() for t in times]
    return [
        Window(times[0] + timedelta(seconds=a), times[0] + timedelta(seconds=b))
        for a, b, ok in flag_runs(seconds, good, step=step)
        if ok
    ]
