"""Work out which instruments observed each flare and store the results."""

import logging
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select

from solar_flare_finder.core import SolarFlare
from solar_flare_finder.core.constants import DETECTION_LISTS
from solar_flare_finder.core.matching import (
    HIDDEN_SOURCES,
    LIST_TOLERANCE,
    flare_list_result,
    hidden_from_spacecraft,
    listed_flares,
    match,
)
from solar_flare_finder.core.observation import UNKNOWN, InstrumentObservation
from solar_flare_finder.core.utils import now
from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.instruments.base import Instrument, NoData
from solar_flare_finder.instruments.sources import Pace, ServerError, ServerStopped, slowly
from solar_flare_finder.storage.models import Flare, Observation, ObservationWindow, UpdateRun

from .build_flare_list import (
    arcsec_to_heliographic,
    build_flare_list,
    update_positions,
    update_rhessi_positions,
)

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
    "hidden",
    "images",
)


class GiveUp(Exception):
    """No more use trying this instrument in this run."""


@contextmanager
def recorded(sessions, source: str):
    """Record success or failure. One broken source must not stop the others."""
    error = None
    try:
        yield
    except Exception as e:
        log.exception("%s failed", source)
        error = f"{type(e).__name__}: {e}"[:500]
    record(sessions, source, error)


def record(sessions, source: str, error: str | None) -> None:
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
    if instrument.spec.detections_only:
        return observe_list(session, instrument, flares)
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


def observe_list(session, instrument: Instrument, flares: list[Flare]) -> None:
    """Results from a flare list. Each detection names its closest flare peak, so a flare near the
    edge of a batch needs the peaks and detections a little beyond it. Read that wide, the answer
    is the same however the flares are split into batches."""
    spec = instrument.spec
    first = min(f.flare_peak for f in flares)
    last = max(f.flare_peak for f in flares)
    near = session.scalars(
        select(Flare)
        .where(Flare.flare_peak.between(first - 2 * LIST_TOLERANCE, last + 2 * LIST_TOLERANCE))
        .order_by(Flare.flare_peak)
    ).all()
    listed = set()
    if any(spec.operating(f.flare_peak) for f in flares):
        try:
            rows, _ = instrument.detections(first - LIST_TOLERANCE, last + LIST_TOLERANCE)
        except NoData as e:
            log.info("%s", e)  # every flare then stays unknown
            rows = []
        detections = [d.peak for d in rows if d.visible_from_earth is True]
        listed = {near[i].id for i in listed_flares([f.flare_peak for f in near], detections)}
    for f in flares:
        is_listed = f.id in listed
        hidden = not is_listed and behind(f, instrument)
        store(session, f, spec.code, flare_list_result(f.flare_peak, spec, is_listed, hidden))
    session.commit()


def behind(flare: Flare, instrument: Instrument) -> bool:
    """Whether a flare was behind the Sun as seen from the spacecraft, by more than its error.

    Only for positions in HIDDEN_SOURCES. Between list rows, the spacecraft's place is interpolated.
    """
    error = HIDDEN_SOURCES.get(flare.position_source)
    if error is None or flare.hpc_x is None:
        return False
    where = arcsec_to_heliographic(flare.flare_peak, flare.hpc_x, flare.hpc_y, error)
    craft = instrument.spacecraft(flare.flare_peak)
    if where is None or craft is None:
        return False
    lon, lat, error_deg = where
    return hidden_from_spacecraft((lon, lat), craft, error_deg)


def decided_until(session, code: str) -> datetime | None:
    """The last day of the flare list that the unknown results were last checked against."""
    run = session.get(UpdateRun, f"{code} list")
    return run.last_success if run else None


def settled(code: str, decided: datetime | None):
    """Results that need no more work. For a flare list, an unknown after its last day is not,
    and neither is one stored before "hidden" was worked out."""
    stale = Observation.status == UNKNOWN
    if decided is not None:
        stale = and_(stale, Flare.flare_peak > decided)
    if code in DETECTION_LISTS:
        stale = or_(stale, and_(Observation.status == UNKNOWN, Observation.hidden.is_(None)))
    return and_(Observation.instrument == code, ~stale)


def flares_between(start: datetime, end: datetime):
    return select(Flare).where(Flare.flare_peak.between(start, end)).order_by(Flare.flare_peak)


def by_day(flares) -> dict:
    out = defaultdict(list)
    for flare in flares:
        out[flare.flare_peak.date()].append(flare)
    return out


def update_instrument(
    sessions, instrument: Instrument, start: datetime, end: datetime, refresh: bool = False
) -> None:
    """Fill in missing results from start to end, or replace them all with refresh."""
    code = instrument.spec.code
    with sessions() as session:
        query = flares_between(start, end)
        known = Observation.instrument == code
        if refresh and not instrument.recheck:
            known &= Observation.status != UNKNOWN
        if not refresh or not instrument.recheck:
            query = query.where(~Flare.observations.any(known))
        failures, in_a_row = [], 0
        for day, flares in by_day(session.scalars(query)).items():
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


def months(start: datetime, end: datetime):
    """The first and last moment of each month from end back to start."""
    while end >= start:
        month = end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        yield max(month, start), end
        end = month - timedelta(microseconds=1)


def finished(session, start: datetime, end: datetime, codes: list[str]) -> bool:
    """Whether every flare already has a settled result for each of these instruments."""
    during = Flare.flare_peak.between(start, end)
    flares = session.scalar(select(func.count()).select_from(Flare).where(during))
    results = select(func.count()).select_from(Observation).join(Flare)
    for code in codes:
        done = session.scalar(results.where(during, settled(code, decided_until(session, code))))
        if done != flares:
            return False
    return True


def mark_decided(sessions, code: str, until: datetime) -> None:
    with sessions() as session:
        run = session.get(UpdateRun, f"{code} list") or UpdateRun(source=f"{code} list")
        run.last_attempt = run.last_success = until
        run.error = None
        session.add(run)
        session.commit()


def fill_in(
    sessions, code: str, start: datetime, end: datetime, pace: Pace, unreadable: Counter
) -> None:
    """One instrument's missing results for a month. Raises GiveUp when it is no use going on."""
    failures = []
    with sessions() as session:
        missing = ~Flare.observations.any(settled(code, decided_until(session, code)))
        flares = session.scalars(flares_between(start, end).where(missing))
        for day, group in by_day(flares).items():
            pace.answered.clear()
            try:
                observe(session, INSTRUMENTS[code], group)
                pace.good_day()
                unreadable[code] = 0
            except ServerStopped as e:
                raise GiveUp(e) from e
            except Exception as e:
                session.rollback()
                log.warning("%s %s: %s", code, day, e)
                failures.append(f"{day}: {e}")
                if isinstance(e, ServerError):
                    continue  # the pace counts these
                unreadable[code] += 1
                if unreadable[code] == MAX_FAILURES:
                    raise GiveUp(f"{MAX_FAILURES} days in a row failed, last {day}: {e}") from e
    if failures:
        raise RuntimeError(f"{len(failures)} days failed, first {failures[0]}")


def backfill(
    sessions, start: datetime, end: datetime, instruments: list[str] | None = None
) -> None:
    """Fill in missing results, newest month first. Safe to stop and run again.

    Without a list of instruments it fills in all of them, and loads each month's positions first.
    """
    codes = list(dict.fromkeys(instruments or INSTRUMENTS))
    unreadable = Counter()
    problems = {}  # the latest for each source, because every one leaves a gap

    def problem(source: str, error: Exception) -> None:
        problems[source] = str(error)
        sources = defaultdict(list)
        for name, reason in problems.items():
            sources[reason].append(name)
        # Recorded at once, because the run can go on for days.
        summary = "; ".join(f"{', '.join(names)}: {why}" for why, names in sources.items())
        record(sessions, "BACKFILL", summary)

    record(sessions, "BACKFILL", None)
    with slowly() as pace:
        for first, last in months(start, end):
            with sessions() as session:
                if finished(session, first, last, codes):
                    continue
            log.info("%s", f"{first:%B %Y}")
            if not instruments:
                with recorded(sessions, "POSITIONS"), sessions() as session:
                    try:
                        update_positions(session, first, last)
                    except Exception as e:
                        problem("POSITIONS", e)
                        raise
                if "POSITIONS" in problems:
                    log.error("Stopping, because results without positions may need redoing")
                    return
            for code in list(codes):
                with recorded(sessions, code):
                    try:
                        fill_in(sessions, code, first, last, pace, unreadable)
                    except Exception as e:
                        problem(code, e)
                        if isinstance(e, GiveUp):
                            codes.remove(code)
                        raise
            if not codes:
                return
        # A full pass checked every unknown flare list result up to the list's last day.
        for code in codes:
            spec = INSTRUMENTS[code].spec
            if spec.detections_only and start <= spec.operational_start:
                try:
                    covered = INSTRUMENTS[code].covered_until()
                except Exception as e:
                    problem(code, e)  # recorded like a failed day, and the run still finishes
                    continue
                if end >= covered:
                    mark_decided(sessions, code, covered)


def newer_list(sessions, code: str) -> None:
    """When the newest flare list covers more than the unknown results were checked against,
    check those flares again. Costs at most one download. Listed flares are kept as they were."""
    instrument = INSTRUMENTS[code]
    covered = instrument.covered_until()
    with sessions() as session:
        decided = decided_until(session, code)
    if decided is not None and covered <= decided:
        return
    with sessions() as session:
        query = flares_between(decided or instrument.spec.operational_start, now())
        missing = query.where(~Flare.observations.any(settled(code, decided)))
        for day, group in by_day(session.scalars(missing)).items():
            observe(session, instrument, group)
    mark_decided(sessions, code, covered)


def update(sessions) -> None:
    """The daily job."""
    end = now()
    with recorded(sessions, "FLARES"), sessions() as session:
        log.info("%d flares", build_flare_list(session))
    with recorded(sessions, "RHESSI_POSITIONS"), sessions() as session:
        log.info("%d new positions from RHESSI", update_rhessi_positions(session))
    with recorded(sessions, "POSITIONS"), sessions() as session:
        log.info("%d new positions", update_positions(session, end - RECHECK, end))
    for code, instrument in INSTRUMENTS.items():
        with recorded(sessions, code):
            if instrument.spec.detections_only:
                newer_list(sessions, code)
            update_instrument(sessions, instrument, end - RECHECK, end, refresh=True)
