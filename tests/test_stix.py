from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text

from solar_flare_finder.core import InstrumentSpec
from solar_flare_finder.core.matching import flare_list_result, listed_flares
from solar_flare_finder.core.observation import NOT_OPERATIONAL, UNKNOWN
from solar_flare_finder.instruments import INSTRUMENTS, stix
from solar_flare_finder.instruments.base import NoData
from solar_flare_finder.instruments.stix import STIX, Detection, parse_list
from solar_flare_finder.pipeline import update
from solar_flare_finder.pipeline.build_flare_list import flare_row
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import Flare, Observation, UpdateRun

STATUSES_STORED = ("observed", "not_observed", "unknown", "not_operational")
LISTED = "listed"  # what visitors see; stored as unknown with flare_flag set
SAMPLE = Path(__file__).parent / "samples" / "stix_flarelist_sample.csv"
MINUTE = timedelta(minutes=1)


def test_sample_times_move_to_earth_and_keep_the_columns():
    rows = parse_list(SAMPLE.read_text())
    assert len(rows) == 11
    first = rows[0]  # the list's first flare, at 01:44:14.670 as seen from Solar Orbiter
    assert first.peak_at_spacecraft == datetime(2021, 2, 14, 1, 44, 14, 670000)
    # Solar Orbiter is 0.497 AU from the Sun and Earth about 1 AU, so Earth sees it 251 s later.
    assert abs((first.peak - first.peak_at_spacecraft).total_seconds() - 250.95) < 0.05
    assert first.solo_lon == pytest.approx(-160.037, abs=0.001)
    assert first.solo_au == pytest.approx(0.497, abs=0.001)


def test_visibility_is_true_false_or_unknown():
    rows = parse_list(SAMPLE.read_text())
    flags = [r.visible_from_earth for r in rows]
    assert flags.count(True) == 7 and flags.count(False) == 2 and flags.count(None) == 2
    visible = next(r for r in rows if r.visible_from_earth)
    assert visible.hpc_earth is not None and visible.hpc_solo is not None
    hidden = next(r for r in rows if r.visible_from_earth is False)
    assert (
        hidden.hpc_earth is None
    )  # the list's Earth position is empty when Earth could not see it


def test_newest_list_is_found_by_its_end_date(monkeypatch):
    names = (
        "STIX_flarelist_w_locations_20210214_20250228_version2_python.csv",
        "STIX_flarelist_w_locations_20210214_20260228_version1_python.csv",
        "STIX_flarelist_w_locations_20210214_20260228_version10_python.csv",
    )
    loaded = []
    monkeypatch.setattr(stix, "_names", lambda day: names)
    monkeypatch.setattr(
        stix, "_load", lambda name: loaded.append(name) or ([], [], datetime(2027, 1, 1))
    )
    STIX().detections(datetime(2024, 1, 1), datetime(2024, 2, 1))
    assert loaded == [names[2]]  # the higher version of the latest list


def test_no_list_in_the_repository_is_no_data(monkeypatch):
    monkeypatch.setattr(stix, "_names", lambda day: ())
    with pytest.raises(NoData):
        STIX().detections(datetime(2024, 1, 1), datetime(2024, 2, 1))


def detection(peak: datetime) -> Detection:
    return Detection(peak, peak, True, 0.0, 0.0, 1.0, None, None, None, None)


def test_a_detection_names_only_its_closest_flare_within_five_minutes():
    peaks = [datetime(2024, 1, 1, 0, 0), datetime(2024, 1, 1, 0, 6)]
    # Closer to the first peak: only the first is named.
    assert listed_flares(peaks, [datetime(2024, 1, 1, 0, 2)]) == {0}
    # Six minutes from the only peak: nothing is named.
    assert listed_flares(peaks[:1], [datetime(2024, 1, 1, 0, 6)]) == set()
    # A tie goes to the earlier peak.
    assert listed_flares(peaks, [datetime(2024, 1, 1, 0, 3)]) == {0}


def test_two_detections_can_name_the_same_flare_but_one_detection_names_one():
    peaks = [datetime(2024, 1, 1, 0, 0), datetime(2024, 1, 1, 0, 30)]
    found = listed_flares(peaks, [datetime(2024, 1, 1, 0, 1), datetime(2024, 1, 1, 0, 4)])
    assert found == {0}


def test_flare_list_results_are_listed_or_unknown_never_not_observed():
    spec = INSTRUMENTS["STIX"].spec
    peak = datetime(2024, 1, 1)
    assert flare_list_result(peak, spec, True).status == UNKNOWN
    assert flare_list_result(peak, spec, True).flare_flag is True
    assert flare_list_result(peak, spec, False).flare_flag is False
    assert flare_list_result(datetime(2020, 1, 1), spec, False).status == NOT_OPERATIONAL
    assert INSTRUMENTS["STIX"].windows(peak, peak) == []


class Listed(STIX):
    """A flare list with detections and a last day that the test chooses."""

    def __init__(self, peaks, covered):
        self.peaks, self.covered = peaks, covered

    def detections(self, start, end):
        return [detection(t) for t in self.peaks if start <= t <= end], self.covered

    def covered_until(self):
        return self.covered


@pytest.fixture
def sessions(tmp_path):
    return open_database(tmp_path / "stix.db")


def add_flares(sessions, *peaks):
    with sessions() as session:
        for i, peak in enumerate(peaks, start=1):
            row = flare_row(
                202400000000 + i, peak - 10 * MINUTE, peak, peak + 10 * MINUTE, "C2.0", 2e-6
            )
            session.add(Flare(**row))
        session.commit()


def results(sessions):
    with sessions() as session:
        rows = session.query(Observation).filter(Observation.instrument == "STIX").all()
        return {o.flare.flare_peak: o.shown_status for o in rows}


def test_one_detection_counts_for_one_flare_across_a_batch_boundary(sessions):
    """Flares on each side of midnight: the detection belongs to the closer one, whichever
    batch the flares are checked in."""
    before, after = datetime(2024, 3, 1, 23, 58), datetime(2024, 3, 2, 0, 3)
    add_flares(sessions, before, after)
    stix_list = Listed([datetime(2024, 3, 2, 0, 1)], datetime(2024, 4, 1))  # 2 min from after
    for a, b in [
        (datetime(2024, 3, 1), datetime(2024, 3, 1, 23, 59)),
        (datetime(2024, 3, 2), datetime(2024, 3, 2, 23, 59)),
    ]:
        update.update_instrument(sessions, stix_list, a, b, refresh=True)
    assert results(sessions) == {before: UNKNOWN, after: LISTED}


def test_a_flare_in_the_list_is_found_from_either_side_of_the_boundary(sessions):
    before, after = datetime(2024, 3, 1, 23, 58), datetime(2024, 3, 2, 0, 3)
    add_flares(sessions, before, after)
    stix_list = Listed([datetime(2024, 3, 1, 23, 57)], datetime(2024, 4, 1))  # 1 min from before
    update.update_instrument(
        sessions, stix_list, datetime(2024, 3, 2), datetime(2024, 3, 2, 23), True
    )
    update.update_instrument(
        sessions, stix_list, datetime(2024, 3, 1), datetime(2024, 3, 1, 23, 59), True
    )
    assert results(sessions) == {before: LISTED, after: UNKNOWN}


def test_unknown_after_the_list_is_checked_again_when_a_newer_list_arrives(sessions, monkeypatch):
    peak = datetime(2024, 7, 1, 12)
    add_flares(sessions, peak)
    old = Listed([], datetime(2024, 6, 2))
    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": old})
    full = (datetime(1995, 1, 1), datetime(2030, 1, 1))
    update.backfill(sessions, *full, ["STIX"])
    assert results(sessions) == {peak: UNKNOWN}
    newer = Listed([peak + 2 * MINUTE], datetime(2024, 8, 1))
    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": newer})
    update.backfill(sessions, *full, ["STIX"])
    assert results(sessions) == {peak: LISTED}
    with sessions() as session:
        assert session.get(UpdateRun, "STIX list").last_success == datetime(2024, 8, 1)


def test_a_list_with_no_detections_leaves_flares_unknown(sessions):
    add_flares(sessions, datetime(2024, 3, 1, 12))
    stix_list = Listed([], datetime(2024, 4, 1))
    update.update_instrument(sessions, stix_list, datetime(2024, 3, 1), datetime(2024, 3, 2), True)
    assert results(sessions) == {datetime(2024, 3, 1, 12): UNKNOWN}


def test_the_spec_says_detections_only():
    spec = INSTRUMENTS["STIX"].spec
    assert isinstance(spec, InstrumentSpec) and spec.detections_only
    assert spec.mission == "Solar Orbiter" and spec.operational_end is None


def table_sql(sessions) -> str:
    with sessions() as session:
        return session.execute(
            text("SELECT sql FROM sqlite_master WHERE name='instrument_observations'")
        ).scalar()


def test_the_table_definition_is_unchanged_and_listed_is_a_flag(tmp_path):
    """A listed flare is stored as unknown with flare_flag set, so the table never changes."""
    sessions = open_database(tmp_path / "schema.db")
    before = table_sql(sessions)
    assert "CHECK (status IN ('observed', 'not_observed', 'unknown', 'not_operational'))" in before
    assert "listed" not in before
    peak = datetime(2024, 3, 1, 12)
    add_flares(sessions, peak)
    update.update_instrument(
        sessions,
        Listed([peak + MINUTE], datetime(2024, 4, 1)),
        peak.date(),
        datetime(2024, 3, 2),
        True,
    )
    assert table_sql(sessions) == before
    with sessions() as session:
        (obs,) = session.scalars(select(Observation).where(Observation.instrument == "STIX"))
        assert (obs.status, obs.flare_flag, obs.shown_status) == (UNKNOWN, True, LISTED)


def test_a_newer_list_rechecks_only_unknowns_after_the_old_last_day(sessions, monkeypatch):
    early, late = datetime(2024, 5, 1, 12), datetime(2024, 7, 1, 12)
    add_flares(sessions, early, late)
    old = Listed([early + MINUTE], datetime(2024, 6, 2))  # lists the early flare, ends in June
    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": old})
    full = (datetime(1995, 1, 1), datetime(2030, 1, 1))
    update.backfill(sessions, *full, ["STIX"])
    assert results(sessions) == {early: LISTED, late: UNKNOWN}
    # A newer list that lists the late flare and, without the early one, drops it.
    newer = Listed([late + MINUTE], datetime(2024, 8, 1))
    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": newer})
    update.newer_list(sessions, "STIX")
    # The early result was decided against the old list and is kept; the late one is checked again.
    assert results(sessions) == {early: LISTED, late: LISTED}
    with sessions() as session:
        assert session.get(UpdateRun, "STIX list").last_success == datetime(2024, 8, 1)
    # Nothing new to check: the list has not moved on, so no work is done.
    newest = Listed([], datetime(2024, 8, 1))
    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": newest})
    update.newer_list(sessions, "STIX")
    assert results(sessions) == {early: LISTED, late: LISTED}


def test_a_newer_list_that_fails_is_recorded_and_changes_nothing(sessions, monkeypatch):
    late = datetime(2024, 7, 1, 12)
    add_flares(sessions, late)
    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": Listed([], datetime(2024, 6, 2))})
    update.backfill(sessions, datetime(1995, 1, 1), datetime(2030, 1, 1), ["STIX"])

    class Down(Listed):
        def covered_until(self):
            raise NoData("repository unreachable")

    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": Down([], None)})
    with pytest.raises(NoData):
        update.newer_list(sessions, "STIX")
    assert results(sessions) == {late: UNKNOWN}


def test_the_backfill_records_a_failed_list_date_and_finishes(sessions, monkeypatch):
    """covered_until runs after the months, so a failure there is recorded, not a crash."""
    add_flares(sessions, datetime(2024, 7, 1, 12))

    class Down(Listed):
        def covered_until(self):
            raise NoData("repository unreachable")

    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": Down([], None)})
    update.backfill(sessions, datetime(1995, 1, 1), datetime(2030, 1, 1), ["STIX"])
    with sessions() as session:
        run = session.get(UpdateRun, "BACKFILL")
        assert run is not None and "repository unreachable" in run.error
        assert session.get(UpdateRun, "STIX list") is None  # nothing was marked decided
