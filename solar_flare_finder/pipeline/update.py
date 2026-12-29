"""Work out which instruments observed each flare and store the results."""

import logging
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import delete, select

from solar_flare_finder.core import SolarFlare
from solar_flare_finder.core.matching import match
from solar_flare_finder.core.observation import UNKNOWN, InstrumentObservation
from solar_flare_finder.core.utils import now
from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.instruments.base import Instrument, NoData
from solar_flare_finder.storage.models import Flare, Observation, ObservationWindow, UpdateRun

from .build_flare_list import build_flare_list, update_positions

log = logging.getLogger(__name__)

RECHECK = timedelta(days=90)  # data arrives late, so recent flares are looked at again
JOIN_GAP = timedelta(minutes=2)  # for drawing: separate images closer than this become one bar
MAX_FAILURES = 3
RESULT_FIELDS = (
    "status",
    "observed_rise",
    "observed_fall",
    "frac_obs",
    "frac_obs_rise",
    "frac_obs_fall",
    "flare_flag",
    "images",
)


@contextmanager
def recorded(sessions, source: str):
    """Record success or failure. One broken source must not stop the others."""
    error = None
    try:
        yield
    except Exception as e:
        log.exception("%s failed", source)
        error = f"{type(e).__name__}: {e}"[:500]
    with sessions() as session:
        run = session.get(UpdateRun, source) or UpdateRun(source=source)
        run.last_attempt, run.error = now(), error
        if error is None:
            run.last_success = run.last_attempt
        session.add(run)
        session.commit()


def joined(spans: list) -> list:
    out = []
    for start, end in spans:
        if out and start - out[-1][1] <= JOIN_GAP:
            out[-1][1] = end
        else:
            out.append([start, end])
    return out


def store(session, flare: Flare, code: str, result: InstrumentObservation) -> None:
    for table in (Observation, ObservationWindow):
        old = delete(table).where(table.flare_id == flare.id, table.instrument == code)
        # Otherwise each delete looks through every loaded flare, which takes hours in a backfill.
        session.execute(old, execution_options={"synchronize_session": False})
    fields = {k: getattr(result, k) for k in RESULT_FIELDS}
    session.add(Observation(flare_id=flare.id, instrument=code, **fields))
    for start, end in joined(result.spans):
        session.add(ObservationWindow(flare_id=flare.id, instrument=code, start=start, end=end))


def observe(session, instrument: Instrument, flares: list[Flare]) -> None:
    """Store results for flares that peaked on the same day."""
    spec = instrument.spec
    start = min(f.flare_start for f in flares) - timedelta(minutes=1)
    end = max(f.flare_end or f.flare_peak for f in flares) + timedelta(minutes=1)
    # Without an end time the result is unknown, so there is no need to download anything.
    dated = any(f.flare_end for f in flares)
    operating = dated and start <= (spec.operational_end or end) and end >= spec.operational_start
    try:
        windows = instrument.windows(start, end) if operating else []
    except NoData as e:
        log.info("%s", e)
        windows = None
    for f in flares:
        result = match(
            SolarFlare(f.flare_start, f.flare_peak, f.flare_end, f.hpc_x, f.hpc_y),
            spec,
            windows or [],
        )
        if windows is None and result.status == "not_observed":
            result = InstrumentObservation(UNKNOWN)
        store(session, f, spec.code, result)
    session.commit()


def update_instrument(
    sessions, instrument: Instrument, start: datetime, end: datetime, refresh: bool = False
) -> None:
    """Fill in missing results from start to end, or replace them all with refresh."""
    code = instrument.spec.code
    with sessions() as session:
        query = select(Flare).where(Flare.flare_peak.between(start, end)).order_by(Flare.flare_peak)
        known = Observation.instrument == code
        if refresh and not instrument.recheck:
            known &= Observation.status != UNKNOWN
        if not refresh or not instrument.recheck:
            query = query.where(~Flare.observations.any(known))
        by_day = defaultdict(list)
        for flare in session.scalars(query):
            by_day[flare.flare_peak.date()].append(flare)

        failures, in_a_row = [], 0
        for day, flares in by_day.items():
            try:
                observe(session, instrument, flares)
                in_a_row = 0
            except Exception as e:
                session.rollback()
                log.warning("%s %s: %s", code, day, e)
                failures.append(f"{day}: {e}")
                in_a_row += 1
                if in_a_row == MAX_FAILURES:
                    break
        if failures:
            raise RuntimeError(f"{len(failures)} days failed, first {failures[0]}")


def backfill(sessions, start: datetime, end: datetime, codes: list[str]) -> None:
    """Fill in missing results. Safe to stop and run again."""
    for code in codes:
        with recorded(sessions, code):
            update_instrument(sessions, INSTRUMENTS[code], start, end)


def update(sessions) -> None:
    """The daily job."""
    end = now()
    with recorded(sessions, "FLARES"), sessions() as session:
        log.info("%d flares", build_flare_list(session))
    with recorded(sessions, "POSITIONS"), sessions() as session:
        log.info("%d new positions", update_positions(session, end - RECHECK, end))
    for code, instrument in INSTRUMENTS.items():
        with recorded(sessions, code):
            update_instrument(sessions, instrument, end - RECHECK, end, refresh=True)
