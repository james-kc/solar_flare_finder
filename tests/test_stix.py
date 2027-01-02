from datetime import datetime, timedelta
from pathlib import Path

import pytest

from solar_flare_finder.core import InstrumentSpec
from solar_flare_finder.core.matching import flare_list_result, listed_flares
from solar_flare_finder.core.observation import LISTED, NOT_OPERATIONAL, UNKNOWN
from solar_flare_finder.instruments import INSTRUMENTS, stix
from solar_flare_finder.instruments.base import NoData
from solar_flare_finder.instruments.stix import STIX, Detection, parse_list
from solar_flare_finder.pipeline import update
from solar_flare_finder.pipeline.build_flare_list import flare_row
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import Flare, Observation, UpdateRun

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
    assert flare_list_result(peak, spec, True).status == LISTED
    assert flare_list_result(peak, spec, False).status == UNKNOWN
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
        return {o.flare.flare_peak: o.status for o in rows}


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


def test_an_old_database_gets_the_listed_status_with_a_backup(tmp_path):
    """Databases made before STIX had a CHECK that allows four statuses. They are rebuilt once."""
    import sqlite3

    from sqlalchemy import text

    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE flares (id INTEGER PRIMARY KEY);"
        "CREATE TABLE instrument_observations (id INTEGER NOT NULL, flare_id BIGINT NOT NULL, "
        "instrument VARCHAR NOT NULL, status VARCHAR NOT NULL, observed_rise BOOLEAN, "
        "observed_fall BOOLEAN, frac_obs FLOAT, frac_obs_rise FLOAT, frac_obs_fall FLOAT, "
        "flare_flag BOOLEAN, images INTEGER, PRIMARY KEY (id), "
        "CONSTRAINT uq_flare_instrument UNIQUE (flare_id, instrument), "
        "CONSTRAINT ck_status CHECK (status IN ('observed', 'not_observed', 'unknown', "
        "'not_operational')), FOREIGN KEY(flare_id) REFERENCES flares (id) ON DELETE CASCADE);"
        "INSERT INTO flares VALUES (1);"
        "INSERT INTO instrument_observations (id, flare_id, instrument, status) "
        "VALUES (1, 1, 'RHESSI', 'observed');"
    )
    db.commit()
    db.close()
    sessions = open_database(path)
    with sessions() as session:
        session.execute(
            text(
                "INSERT INTO instrument_observations (flare_id, instrument, status) "
                "VALUES (1, 'STIX', 'listed')"
            )
        )
        session.commit()
        kept = session.execute(text("SELECT status FROM instrument_observations ORDER BY id")).all()
    assert [row[0] for row in kept] == ["observed", "listed"]
    assert (tmp_path / "old.db.before-listed.bak").exists()
    open_database(path)  # a second start changes nothing
