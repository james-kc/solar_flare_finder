"""Hidden from STIX: the geometry, where Solar Orbiter was between list rows, and what is stored."""

from datetime import datetime, timedelta
from pathlib import Path

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time
from sqlalchemy import select
from sunpy.coordinates import HeliographicStonyhurst, Helioprojective

from solar_flare_finder.core.matching import (
    HIDDEN_SOURCES,
    angle_deg,
    flare_list_result,
    hidden_from_spacecraft,
)
from solar_flare_finder.core.observation import NOT_OPERATIONAL, UNKNOWN
from solar_flare_finder.instruments import INSTRUMENTS, stix
from solar_flare_finder.instruments.stix import MAX_GAP, STIX, Detection, parse_list
from solar_flare_finder.pipeline import update
from solar_flare_finder.pipeline.build_flare_list import arcsec_to_heliographic, flare_row
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import Flare, Observation

DAY = datetime(2024, 3, 1, 12)
HOUR = timedelta(hours=1)
SAMPLE = Path(__file__).parent / "samples" / "stix_flarelist_sample.csv"
NEAR_CENTRE = 2.98  # degrees: HEK's 50 arcsec at disk centre, as used in the margin


def craft_at(lon, lat=0.0):
    """Solar Orbiter at a fixed place, with a list that names nothing."""
    return _Craft(lon, lat)


class _Craft(STIX):
    def __init__(self, lon, lat, listed_peaks=()):
        self.place, self.listed_peaks = (lon, lat), list(listed_peaks)

    def spacecraft(self, when):
        return self.place

    def detections(self, start, end):
        rows = [_detection(t) for t in self.listed_peaks if start <= t <= end]
        return rows, datetime(2030, 1, 1)

    def covered_until(self):
        return datetime(2030, 1, 1)


def _detection(peak):
    return Detection(peak, peak, True, 0.0, 0.0, 1.0, None, None, None, None)


def _row(peak, lon, lat=0.0):
    return Detection(peak, peak, None, lon, lat, 1.0, None, None, None, None)


@pytest.fixture
def sessions(tmp_path):
    return open_database(tmp_path / "hidden.db")


def add_flare(sessions, peak, hpc=(0.0, 0.0), source="HEK", id=202400000001):
    with sessions() as session:
        row = flare_row(
            id,
            peak - timedelta(minutes=10),
            peak,
            peak + timedelta(minutes=10),
            "C2.0",
            2e-6,
            hpc_x=hpc[0],
            hpc_y=hpc[1],
            position_source=source,
        )
        session.add(Flare(**row))
        session.commit()


def shown(sessions):
    with sessions() as session:
        (obs,) = session.scalars(select(Observation).where(Observation.instrument == "STIX"))
        return obs.shown_status, obs.hidden, obs.flare_flag


def test_a_flare_behind_the_sun_as_seen_from_the_spacecraft_is_hidden():
    assert hidden_from_spacecraft((0.0, 0.0), (180.0, 0.0), error_deg=NEAR_CENTRE)
    assert hidden_from_spacecraft((0.0, 0.0), (0.0, 0.0), error_deg=NEAR_CENTRE) is False


def test_a_flare_just_past_the_limb_stays_unknown_because_its_error_could_put_it_there():
    # The limb is 90 degrees away. The margin at disk centre is 3 x 2.98 + 0.5 = 9.45 degrees.
    assert hidden_from_spacecraft((97.0, 0.0), (0.0, 0.0), NEAR_CENTRE) is False
    assert hidden_from_spacecraft((101.0, 0.0), (0.0, 0.0), NEAR_CENTRE) is True


def test_the_margin_grows_towards_the_limb_as_seen_from_earth():
    # At 0.95 of the radius the same 50 arcsec is about 8.8 degrees, so 101 degrees is not enough.
    where = arcsec_to_heliographic(DAY, 0.95 * 960.0, 0.0, 50.0)
    assert where is not None and where[2] > 8.5
    assert hidden_from_spacecraft((101.0, 0.0), (0.0, 0.0), where[2]) is False


def test_a_flare_beyond_the_limb_as_seen_from_earth_has_no_heliographic_position():
    assert arcsec_to_heliographic(DAY, 1000.0, 0.0, 30.0) is None
    assert arcsec_to_heliographic(DAY, 0.0, 970.0, 30.0) is None


def test_heliographic_round_trip_matches_the_sun_as_seen_from_earth():
    """Stonyhurst degrees to helioprojective and back, with B0 and the position angle included."""
    when = Time(DAY)
    for lon, lat in [(0.0, 0.0), (60.0, 10.0), (-45.0, -30.0)]:
        hgs = HeliographicStonyhurst(lon * u.deg, lat * u.deg, obstime=when)
        hpc = SkyCoord(hgs).transform_to(Helioprojective(obstime=when, observer="earth"))
        got = arcsec_to_heliographic(DAY, hpc.Tx.to_value(u.arcsec), hpc.Ty.to_value(u.arcsec), 30)
        assert got[0] == pytest.approx(lon, abs=1e-6)
        assert got[1] == pytest.approx(lat, abs=1e-6)


def test_the_stonyhurst_longitude_of_listed_flares_matches_the_list():
    """The sample's visible flares, converted from their Earth positions, agree with the list.

    Near the limb the list's own numbers differ by up to a third of a degree (over the full list,
    the median difference is 0.00 degrees and 89% are within 0.1), so the tolerance is 0.5 degrees.
    """
    rows = [r for r in parse_list(SAMPLE.read_text()) if r.hpc_earth and r.hgs_lon is not None]
    compared = 0
    for row in rows:
        where = arcsec_to_heliographic(row.peak, *row.hpc_earth, 50.0)
        if where is None:  # the list gives a position just past our limb: unknown, as designed
            continue
        compared += 1
        assert where[0] == pytest.approx(row.hgs_lon, abs=0.5)
        assert where[1] == pytest.approx(row.hgs_lat, abs=0.5)
    assert compared >= 4


def test_the_spacecraft_is_interpolated_between_rows(monkeypatch):
    rows = [_row(DAY, 10.0, 1.0), _row(DAY + 2 * HOUR, 30.0, 3.0)]
    times = [r.peak for r in rows]
    monkeypatch.setattr(stix, "_newest", lambda: (rows, times, datetime(2030, 1, 1)))
    assert STIX().spacecraft(DAY + HOUR) == pytest.approx((20.0, 2.0))
    assert STIX().spacecraft(DAY) == pytest.approx((10.0, 1.0))  # exactly a row
    assert STIX().spacecraft(DAY + 2 * HOUR) == pytest.approx((30.0, 3.0))  # the last row


def test_the_spacecraft_longitude_goes_the_short_way_round_180(monkeypatch):
    rows = [_row(DAY, 170.0), _row(DAY + 2 * HOUR, -170.0)]
    times = [r.peak for r in rows]
    monkeypatch.setattr(stix, "_newest", lambda: (rows, times, datetime(2030, 1, 1)))
    lon, _ = STIX().spacecraft(DAY + HOUR)
    assert abs(lon) == pytest.approx(180.0)  # not 0, which the long way round would give


def test_no_extrapolation_before_the_first_row_or_after_the_last(monkeypatch):
    rows = [_row(DAY, 10.0), _row(DAY + 2 * HOUR, 30.0)]
    times = [r.peak for r in rows]
    monkeypatch.setattr(stix, "_newest", lambda: (rows, times, datetime(2030, 1, 1)))
    assert STIX().spacecraft(DAY - MAX_GAP) is None
    assert STIX().spacecraft(DAY + 3 * HOUR) is None


def test_a_gap_longer_than_the_longest_allowed_is_unknown(monkeypatch):
    assert MAX_GAP == timedelta(days=14)
    rows = [_row(DAY, 10.0), _row(DAY + MAX_GAP + HOUR, 30.0)]
    times = [r.peak for r in rows]
    monkeypatch.setattr(stix, "_newest", lambda: (rows, times, datetime(2030, 1, 1)))
    assert STIX().spacecraft(DAY + HOUR) is None
    rows = [_row(DAY, 10.0), _row(DAY + MAX_GAP, 30.0)]  # exactly the limit is allowed
    times = [r.peak for r in rows]
    monkeypatch.setattr(stix, "_newest", lambda: (rows, times, datetime(2030, 1, 1)))
    assert STIX().spacecraft(DAY + HOUR) == pytest.approx((10.0 + 20.0 / 14 / 24, 0.0), abs=1e-6)


def test_a_listed_flare_is_never_hidden():
    spec = INSTRUMENTS["STIX"].spec
    result = flare_list_result(DAY, spec, listed=True, hidden=True)
    assert (result.status, result.flare_flag, result.hidden) == (UNKNOWN, True, False)
    result = flare_list_result(DAY, spec, listed=False, hidden=True)
    assert (result.flare_flag, result.hidden) == (False, True)
    assert flare_list_result(datetime(2020, 1, 1), spec, False, True).status == NOT_OPERATIONAL


def test_only_sources_with_an_assumed_error_can_hide_a_flare():
    assert set(HIDDEN_SOURCES) == {"HEK"}
    assert angle_deg((0.0, 0.0), (180.0, 0.0)) == pytest.approx(180.0)


def test_a_flare_behind_the_sun_is_hidden_and_shown_so(sessions):
    add_flare(sessions, DAY, hpc=(0.0, 0.0), source="HEK")
    update.update_instrument(sessions, craft_at(180.0), DAY.date(), datetime(2024, 3, 2), True)
    assert shown(sessions) == ("hidden", True, False)


def test_a_flare_in_the_list_is_listed_even_when_the_geometry_says_hidden(sessions):
    add_flare(sessions, DAY, hpc=(0.0, 0.0), source="HEK")
    craft = _Craft(180.0, 0.0, listed_peaks=[DAY + timedelta(minutes=1)])
    update.update_instrument(sessions, craft, DAY.date(), datetime(2024, 3, 2), True)
    assert shown(sessions) == ("listed", False, True)


def test_a_flare_with_an_approximate_position_is_never_hidden(sessions):
    add_flare(sessions, DAY, hpc=(0.0, 0.0), source="SWPC")
    update.update_instrument(sessions, craft_at(180.0), DAY.date(), datetime(2024, 3, 2), True)
    assert shown(sessions) == ("unknown", False, False)


def test_a_flare_beyond_the_limb_or_without_a_position_stays_unknown(sessions):
    add_flare(sessions, DAY, hpc=(1200.0, 0.0), source="HEK")
    update.update_instrument(sessions, craft_at(180.0), DAY.date(), datetime(2024, 3, 2), True)
    assert shown(sessions) == ("unknown", False, False)
    with sessions() as session:
        session.execute(
            Flare.__table__.update().values(hpc_x=None, hpc_y=None, position_source=None)
        )
        session.commit()
    update.update_instrument(sessions, craft_at(180.0), DAY.date(), datetime(2024, 3, 2), True)
    assert shown(sessions) == ("unknown", False, False)


def test_a_flare_after_the_end_of_the_list_stays_unknown(sessions, monkeypatch):
    rows = [_row(DAY - 10 * HOUR, 0.0)]
    monkeypatch.setattr(stix, "_newest", lambda: (rows, [r.peak for r in rows], DAY))
    add_flare(sessions, DAY, hpc=(0.0, 0.0), source="HEK")
    update.update_instrument(sessions, STIX(), DAY.date(), datetime(2024, 3, 2), True)
    assert shown(sessions) == ("unknown", False, False)


def test_a_changed_position_changes_the_answer(sessions):
    add_flare(sessions, DAY, hpc=(0.0, 0.0), source="HEK")
    craft = craft_at(180.0)
    update.update_instrument(sessions, craft, DAY.date(), datetime(2024, 3, 2), True)
    assert shown(sessions)[0] == "hidden"
    with sessions() as session:  # as an update would move it: a new position, from HEK
        flare = session.get(Flare, 202400000001)
        flare.hpc_x, flare.hpc_y = 0.0, 0.0
        flare.position_source = "SWPC"  # no longer good enough to hide it
        session.commit()
    update.update_instrument(sessions, craft, DAY.date(), datetime(2024, 3, 2), True)
    assert shown(sessions)[0] == "unknown"


def test_results_without_a_hidden_answer_are_worked_out_again(sessions, monkeypatch):
    """Stored before the column existed: hidden is empty, so the result is not settled."""
    add_flare(sessions, DAY, hpc=(0.0, 0.0), source="HEK")
    with sessions() as session:
        session.add(Observation(flare_id=202400000001, instrument="STIX", status=UNKNOWN))
        session.commit()
    end = datetime(2030, 1, 1)
    with sessions() as session:
        assert update.finished(session, DAY.replace(day=1), end, ["STIX"]) is False
    monkeypatch.setattr(update, "INSTRUMENTS", {"STIX": craft_at(180.0)})
    update.backfill(sessions, datetime(1995, 1, 1), end, ["STIX"])
    assert shown(sessions) == ("hidden", True, False)
    with sessions() as session:
        assert update.finished(session, datetime(1995, 1, 1), end, ["STIX"]) is True


def test_a_stored_unknown_with_no_hidden_answer_does_not_count_for_other_instruments(sessions):
    add_flare(sessions, DAY, hpc=(0.0, 0.0), source="HEK")
    with sessions() as session:
        session.add(Observation(flare_id=202400000001, instrument="AIA", status="not_observed"))
        session.commit()
        assert update.finished(session, datetime(1995, 1, 1), datetime(2030, 1, 1), ["AIA"])


def test_an_old_database_gets_the_hidden_column_at_start_up(tmp_path):
    """A column that may be empty is added when the database opens, as #41 does for others."""
    import sqlite3

    path = tmp_path / "old.db"
    open_database(path)  # creates every table
    con = sqlite3.connect(path)
    con.execute("ALTER TABLE instrument_observations DROP COLUMN hidden")
    con.commit()
    con.close()
    open_database(path)
    con = sqlite3.connect(path)
    columns = [row[1] for row in con.execute("PRAGMA table_info(instrument_observations)")]
    assert "hidden" in columns
