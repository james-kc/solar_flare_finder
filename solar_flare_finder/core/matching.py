"""Decide whether an instrument observed a flare. Shared by every instrument."""

import math
from datetime import datetime, timedelta
from itertools import pairwise

from .constants import InstrumentSpec
from .flare import SolarFlare
from .observation import (
    NOT_OBSERVED,
    NOT_OPERATIONAL,
    OBSERVED,
    UNKNOWN,
    InstrumentObservation,
    Window,
)
from .utils import fraction_covered, interval_intersection, merge_intervals

MINUTE = timedelta(minutes=1)


def flare_period(
    start: datetime, peak: datetime, end: datetime | None
) -> tuple[datetime, datetime] | None:
    """When the flare started and ended, or None if that is not known."""
    if end is None:
        return None
    # GOES times have one-minute resolution, so a phase can appear to last no time at all.
    if start == peak:
        start -= MINUTE
    if peak == end:
        end += MINUTE
    return (start, end) if start < peak < end else None


def match(flare: SolarFlare, spec: InstrumentSpec, windows: list[Window]) -> InstrumentObservation:
    result = _match(flare, spec, windows)
    if spec.has_slit:
        result.slit_checked = True
        period = flare_period(flare.start, flare.peak, flare.end)
        if period and result.status != NOT_OPERATIONAL:
            _nearest_slit(result, flare, *period, windows)
    return result


def _nearest_slit(result, flare: SolarFlare, start, end, windows: list[Window]) -> None:
    """Describe the raster that was closest to the flare, then the one overlapping it longest.

    Only rasters during the flare count. Unlike observed, this does not need the flare to be inside.
    """
    candidates = [w for w in windows if w.slit and w.start < end and w.end > start]
    if not candidates:
        return

    def key(w):
        overlap = min(w.end, end) - max(w.start, start)
        return (slit_distance(w, flare) or 0, -overlap.total_seconds())

    best = min(candidates, key=key)
    details = best.slit
    result.slit_distance = slit_distance(best, flare)
    result.slit_mode = details.mode
    result.slit_seconds = details.seconds
    result.slit_lines = details.lines
    result.slit_study = details.study
    result.slit_url = details.url


def slit_distance(window: Window, flare: SolarFlare) -> float | None:
    """Arcsec from the flare to the nearest edge of the raster, 0 inside. None if unknown."""
    if window.full_sun or flare.loc_x is None or flare.loc_y is None:
        return None
    dx = max(abs(flare.loc_x - window.xcen) - window.slit.width / 2, 0)
    dy = max(abs(flare.loc_y - window.ycen) - window.slit.height / 2, 0)
    return math.hypot(dx, dy)


def _match(flare: SolarFlare, spec: InstrumentSpec, windows: list[Window]) -> InstrumentObservation:
    peak = flare.peak
    if not spec.operating(peak):
        return InstrumentObservation(NOT_OPERATIONAL)
    period = flare_period(flare.start, peak, flare.end)
    if period is None:
        return InstrumentObservation(UNKNOWN)
    start, end = period

    windows = [w for w in windows if w.start < end and w.end > start]
    if spec.needs_pointing and windows:
        if flare.loc_x is None or flare.loc_y is None:
            windows = [w for w in windows if w.full_sun]
            if not windows:
                return InstrumentObservation(UNKNOWN)
        else:
            windows = [w for w in windows if w.full_sun or w.contains(flare.loc_x, flare.loc_y)]

    merged = merge_intervals([[w.start, w.end] for w in windows])
    spans = [list(s) for s in interval_intersection(merged, [[start, end]])]

    result = InstrumentObservation(
        OBSERVED if spans else NOT_OBSERVED,
        observed_rise=any(a < peak for a, _ in spans),
        observed_fall=any(b > peak for _, b in spans),
        spans=spans,
        images=sum(w.image for w in windows) or None,
    )
    if not spec.snapshots:
        result.frac_obs = fraction_covered(spans, start, end)
        result.frac_obs_rise = fraction_covered(spans, start, peak)
        result.frac_obs_fall = fraction_covered(spans, peak, end)
    if spec.has_flare_flag:
        result.flare_flag = any(w.flare_flag for w in windows)
    return result


def by_instrument(windows, start: datetime, end: datetime) -> dict[str, list]:
    """When each instrument was observing between start and end."""
    out = {}
    for w in windows:
        a, b = max(w.start, start), min(w.end, end)
        if a < b:
            out.setdefault(w.instrument, []).append([a, b])
    return {name: merge_intervals(periods) for name, periods in out.items()}


def all_at_once(periods: dict[str, list]) -> list:
    """When every one of these instruments was observing."""
    times = sorted({t for spans in periods.values() for span in spans for t in span})
    return merge_intervals(
        [a, b]
        for a, b in pairwise(times)
        if all(any(s <= a and b <= e for s, e in spans) for spans in periods.values())
    )


def observing_time(spans: list, start: datetime, end: datetime, snapshots: bool) -> list:
    """Stored spans as time observing. An image counts a minute either side, within the flare."""
    if snapshots:
        spans = [[max(start, a - MINUTE), min(end, b + MINUTE)] for a, b in spans]
    return merge_intervals(spans)


def shared_time(periods: dict[str, list]) -> timedelta:
    """How long every one of these instruments observed at once, periods added together."""
    return sum((b - a for a, b in all_at_once(periods)), timedelta(0))
