"""Decide whether an instrument observed a flare. Shared by every instrument."""

from datetime import timedelta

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


def match(flare: SolarFlare, spec: InstrumentSpec, windows: list[Window]) -> InstrumentObservation:
    start, peak, end = flare.start, flare.peak, flare.end

    if not spec.operating(peak):
        return InstrumentObservation(NOT_OPERATIONAL)
    if end is None:
        return InstrumentObservation(UNKNOWN)

    # GOES times have one-minute resolution, so a phase can appear to last no time at all.
    if start == peak:
        start -= MINUTE
    if peak == end:
        end += MINUTE
    if not start < peak < end:
        return InstrumentObservation(UNKNOWN)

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
