"""Decide whether an instrument observed a flare. Shared by every instrument."""

from bisect import bisect_left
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
LIST_TOLERANCE = timedelta(minutes=5)
"""How far apart a flare list's peak and a GOES peak can be and still name the same flare."""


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


def listed_flares(peaks: list[datetime], detections: list[datetime]) -> set[int]:
    """Indexes of the flare peaks that a detection list names.

    Each detection names only its closest peak, within LIST_TOLERANCE; a tie goes to the earlier
    peak. So a detection never names two flares. The answer for a flare depends on every peak
    within two tolerances of it, so pass those, or the result near a batch's edges can change.
    """
    order = sorted(range(len(peaks)), key=lambda i: peaks[i])
    times = [peaks[i] for i in order]
    named = set()
    for t in detections:
        k = bisect_left(times, t)
        near = [j for j in (k - 1, k) if 0 <= j < len(times)]
        if not near:
            continue
        j = min(near, key=lambda j: (abs(times[j] - t), times[j]))
        if abs(times[j] - t) <= LIST_TOLERANCE:
            named.add(order[j])
    return named


def flare_list_result(peak: datetime, spec: InstrumentSpec, listed: bool) -> InstrumentObservation:
    """A flare list says only whether a flare is in it: unknown otherwise, never not observed.

    The answer is stored as UNKNOWN with flare_flag set, so the database keeps its four statuses.
    """
    if not spec.operating(peak):
        return InstrumentObservation(NOT_OPERATIONAL)
    return InstrumentObservation(UNKNOWN, flare_flag=listed)
