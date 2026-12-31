from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, select

from solar_flare_finder.core import InstrumentSpec, Window
from solar_flare_finder.instruments.base import Instrument, NoData
from solar_flare_finder.pipeline import build_flare_list as flares
from solar_flare_finder.pipeline import update
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import (
    Flare,
    Observation,
    ObservationWindow,
    Ranking,
    UpdateRun,
)

PEAK = datetime(2013, 11, 9, 6, 32)
MINUTE = timedelta(minutes=1)
HEADER = (
    "time,start_time,end_time,flare_id,xrsb_irrad,xrsb_irrad_source,flare_class,flare_loc_swpc_hgs_lon,"
    "flare_loc_swpc_hgs_lat,flare_loc_xrs_hpc_x,flare_loc_xrs_hpc_y,active_region\n"
)


class Fake(Instrument):
    spec = InstrumentSpec("FAKE", "Fake", datetime(2010, 1, 1), None, needs_pointing=True)
    error = None

    def windows(self, start, end):
        if self.error:
            raise self.error
        return [Window(PEAK - 5 * MINUTE, PEAK + 60 * MINUTE, 0, 0, 200, 200)]


@pytest.fixture
def sessions(tmp_path):
    return open_database(tmp_path / "test.db")


def row(id=201311090620, **changes):
    values = flares.flare_row(id, PEAK - 10 * MINUTE, PEAK, PEAK + 10 * MINUTE, "C3.4", 3.4e-6)
    return values | {"hpc_x": 50.0, "hpc_y": 10.0, "position_source": "SWPC"} | changes


def save(sessions, *rows):
    with sessions() as session:
        flares.save_flares(session, list(rows), datetime(1995, 1, 1), datetime(2030, 1, 1))


def run(sessions, instrument, refresh=True):
    update.update_instrument(
        sessions, instrument, datetime(2013, 1, 1), datetime(2014, 1, 1), refresh
    )


def test_report():
    text = HEADER + (
        "2013-11-09 06:32:00,2013-11-09 06:20:00,,201311090620,3.4e-06,GOES-15,C3.4,5,-10,,,11890\n"
        "2024-05-01 06:32:00,2024-05-01 06:20:00,2024-05-01 06:40:00,"
        "202405010620,1e-6,GOES-16,C1.0,,,7,,\n"
    )
    first, second = flares.parse_report(text, datetime(1995, 1, 1))
    assert first["flare_end"] is None and first["noaa_ar"] == 11890
    assert (first["hpc_x"], first["hpc_y"]) == pytest.approx((83.5, -226.9), abs=0.5)  # from sunpy
    assert (first["satellite"], second["satellite"]) == (15, 16)
    assert second["position_source"] is None  # one coordinate is not a position


def test_hek_match_uses_the_whole_flare():
    flare = Flare(**row())
    late, other = (PEAK + 6 * MINUTE, 1.0, 1.0), (PEAK + 30 * MINUTE, 2.0, 2.0)
    assert flares.find_position([other, late], flare) == late
    assert flares.find_position([other], flare) is None


def test_update_twice_gives_one_result(sessions):
    save(sessions, row())
    run(sessions, Fake())
    run(sessions, Fake())
    with sessions() as session:
        (result,) = session.scalars(select(Observation))
        assert (result.status, result.frac_obs, result.frac_obs_rise) == ("observed", 0.75, 0.5)
        assert len(session.scalars(select(ObservationWindow)).all()) == 1


def rankings(sessions):
    with sessions() as session:
        return [(r.together, r.share) for r in session.scalars(select(Ranking))]


def test_ranking_follows_the_results(sessions):
    save(sessions, row())
    assert rankings(sessions) == []  # not checked yet
    run(sessions, Fake())
    run(sessions, Fake())
    assert rankings(sessions) == [(1, 0.75)]
    save(sessions, row(hpc_x=900.0))  # its results are forgotten
    assert rankings(sessions) == []
    run(sessions, Fake())
    assert rankings(sessions) == [(0, 0)]


def test_daily_ranking_corrects_every_flare(sessions, monkeypatch):
    monkeypatch.setattr(update, "RANK_BATCH", 1)
    save(sessions, row(), row(id=201311090621), row(id=201311090622, flare_end=None))
    run(sessions, Fake())
    with sessions() as session:
        session.execute(delete(Ranking))
        session.add(Ranking(flare_id=201311090620, together=0, share=0))  # out of date
        session.add(Flare(**row(id=1)))  # not checked, but ranked
        session.flush()
        session.add(Ranking(flare_id=1, together=5, share=1))
        session.commit()
        update.rank_all(session)
    assert sorted(rankings(sessions)) == [(0, 0), (1, 0.75), (1, 0.75)]


def test_number_of_images_is_stored(sessions):
    class Camera(Fake):
        def windows(self, start, end):
            times = (PEAK + n * MINUTE for n in (-1, 0, 1))
            return [Window(t, t + MINUTE / 60, 0, 0, 200, 200, image=True) for t in times]

    save(sessions, row())
    run(sessions, Camera())
    with sessions() as session:
        assert session.scalar(select(Observation.images)) == 3


def test_changed_flare_is_worked_out_again(sessions):
    save(sessions, row())
    run(sessions, Fake())
    save(sessions, row(hpc_x=900.0))
    run(sessions, Fake(), refresh=False)
    with sessions() as session:
        assert session.scalar(select(Observation.status)) == "not_observed"


def test_hek_position_survives_a_new_report(sessions):
    save(sessions, row(hpc_x=1.0, position_source="HEK"))
    save(sessions, row())
    with sessions() as session:
        assert session.scalar(select(Flare.hpc_x)) == 1.0


def test_flares_dropped_by_noaa_are_removed_but_not_most_of_them(sessions):
    rows = [row(id) for id in range(20)]
    save(sessions, *rows)
    save(sessions, *rows[1:])
    with sessions() as session:
        assert len(session.scalars(select(Flare)).all()) == 19
    with pytest.raises(RuntimeError):
        save(sessions, rows[1])


def test_unpublished_data_is_unknown(sessions):
    save(sessions, row())
    instrument = Fake()
    instrument.error = NoData("not yet")
    run(sessions, instrument)
    with sessions() as session:
        assert session.scalar(select(Observation.status)) == "unknown"


def test_failed_source_keeps_old_results_and_is_recorded(sessions):
    save(sessions, row())
    instrument = Fake()
    run(sessions, instrument)
    instrument.error = OSError("server down")
    with update.recorded(sessions, "FAKE"):
        run(sessions, instrument)
    with sessions() as session:
        assert session.scalar(select(Observation.status)) == "observed"
        assert "server down" in session.scalar(select(UpdateRun.error))


def test_final_results_are_not_downloaded_again(sessions):
    save(sessions, row())
    instrument = Fake()
    instrument.recheck = False
    instrument.error = NoData("not yet")
    run(sessions, instrument)
    instrument.error = None
    run(sessions, instrument)  # unknown, so it is tried again
    instrument.error = OSError("should not be called")
    run(sessions, instrument)
    with sessions() as session:
        assert session.scalar(select(Observation.status)) == "observed"


def test_flares_without_an_end_need_no_download(sessions):
    save(sessions, row(flare_end=None))
    instrument = Fake()
    instrument.error = OSError("should not be called")
    run(sessions, instrument)
    with sessions() as session:
        assert session.scalar(select(Observation.status)) == "unknown"
