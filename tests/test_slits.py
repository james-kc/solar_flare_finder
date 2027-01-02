"""Where the IRIS and EIS slits were: parsing, the distance, and loading results again."""

import io
import json
import math
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from solar_flare_finder.core import InstrumentSpec, Slit, SolarFlare, Window
from solar_flare_finder.core.matching import match
from solar_flare_finder.core.observation import NOT_OBSERVED, NOT_OPERATIONAL, OBSERVED
from solar_flare_finder.instruments import INSTRUMENTS, sources
from solar_flare_finder.pipeline import update
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import Flare, Observation
from solar_flare_finder.web.filters import columns
from solar_flare_finder.web.schemas import ObservationOut

SAMPLES = Path(__file__).parent / "samples"
T = datetime(2014, 3, 31, 19, 0)
SPEC = InstrumentSpec("X", "M", datetime(2013, 1, 1), None, needs_pointing=True, has_slit=True)


def at(minutes):
    return T + timedelta(minutes=minutes)


def raster(a, b, x, y, width, height, seconds=None, lines=None, mode=None):
    """A raster covering x, y, with the area used for observed set wide, as HCR does."""
    mode = mode or ("sit_and_stare" if width == 0 else "raster")
    slit = Slit(width, height, mode=mode, seconds=seconds, lines=lines)
    return Window(at(a), at(b), x, y, 400, 400, slit=slit)


def flare(x=None, y=None, start=-5, end=25):
    return SolarFlare(at(start), at(10), at(end), x, y)


def test_a_raster_that_contains_the_flare_is_zero_away():
    r = match(flare(10, 10), SPEC, [raster(0, 20, 0, 0, 40, 40)])
    assert (r.status, r.slit_distance, r.slit_mode) == (OBSERVED, 0, "raster")


def test_distance_is_to_the_nearest_edge_not_the_centre():
    r = match(flare(50, 0), SPEC, [raster(0, 20, 0, 0, 40, 40)])
    assert r.slit_distance == pytest.approx(30)  # 50 minus the half width of 20


def test_distance_uses_both_axes_at_a_corner():
    r = match(flare(23, 24), SPEC, [raster(0, 20, 0, 0, 40, 40)])
    assert r.slit_distance == pytest.approx(math.hypot(3, 4))


def test_the_raster_closest_to_the_flare_is_chosen_not_the_longest():
    near = raster(0, 5, 100, 0, 10, 10, lines="Si IV")  # the flare is on its edge
    far_but_longer = raster(0, 25, 0, 0, 10, 10, lines="C II")  # 90 arcsec away
    r = match(flare(95, 0), SPEC, [far_but_longer, near])
    assert (r.slit_lines, r.slit_distance) == ("Si IV", 0)


def test_on_a_tie_the_raster_overlapping_the_flare_longest_is_chosen():
    short = raster(0, 12, 0, 0, 10, 10, lines="Si IV")
    long = raster(0, 25, 0, 0, 10, 10, lines="C II")
    r = match(flare(100, 0), SPEC, [short, long])
    assert r.slit_lines == "C II"


def test_a_raster_that_misses_the_flare_in_time_is_not_used():
    r = match(flare(0, 0), SPEC, [raster(30, 40, 0, 0, 10, 10)])
    assert (r.status, r.slit_distance, r.slit_mode) == (NOT_OBSERVED, None, None)
    assert r.slit_checked is True


def test_not_observed_keeps_its_distance_but_observed_does_not_change():
    # Outside the wide area that observed uses, so not observed, as before.
    r = match(flare(250, 0), SPEC, [raster(0, 20, 0, 0, 10, 10, seconds=64)])
    assert r.status == NOT_OBSERVED
    assert r.slit_distance == pytest.approx(245)
    assert r.slit_seconds == 64


def test_sit_and_stare_has_zero_width_and_a_distance_to_its_point():
    r = match(flare(3, 100), SPEC, [raster(0, 20, 0, 0, 0, 30)])
    assert (r.slit_mode, r.slit_distance) == ("sit_and_stare", pytest.approx(math.hypot(3, 85)))


def test_unknown_flare_position_gives_no_distance_but_keeps_details():
    r = match(flare(None, None), SPEC, [raster(0, 20, 0, 0, 10, 10, seconds=1, lines="C II")])
    assert (r.slit_checked, r.slit_distance, r.slit_mode) == (True, None, "raster")
    assert (r.slit_seconds, r.slit_lines) == (1, "C II")


def test_a_flare_with_no_end_time_is_checked_but_has_no_details():
    no_end = SolarFlare(at(-5), at(10), None, 0, 0)
    r = match(no_end, SPEC, [raster(0, 20, 0, 0, 10, 10)])
    assert (r.status, r.slit_checked, r.slit_distance) == ("unknown", True, None)


def test_instruments_without_a_slit_have_no_details():
    plain = InstrumentSpec("P", "M", datetime(2013, 1, 1), None, needs_pointing=True)
    r = match(flare(0, 0), plain, [raster(0, 20, 0, 0, 10, 10)])
    assert (r.slit_checked, r.slit_distance, r.slit_mode) == (None, None, None)


def sample_events(name):
    return json.loads((SAMPLES / f"hcr_{name}.json").read_bytes())["Events"]


def test_iris_sample_values_from_the_registry():
    windows = sources.parse_hcr(sample_events("iris"), "IRIS")
    assert [w.slit.mode for w in windows] == ["raster", "sit_and_stare", "raster"]
    # The Raster group's average time per raster; for a sit-and-stare, per exposure.
    assert [w.slit.seconds for w in windows] == [
        pytest.approx(1084.36, abs=0.01),
        pytest.approx(31.23, abs=0.01),
        pytest.approx(12631.2, abs=0.01),
    ]
    assert windows[1].slit.width == 0 and windows[1].slit.height == pytest.approx(119.35)
    assert windows[1].slit.lines.startswith("C I 1354, C I 1356, C II 1335")
    assert windows[2].slit.lines == (
        "C II 1335, C II 1336, Fe II 1406, Mg II k 2796, Ni II 1335, O IV 1401, O IV 1405, "
        "S I 1334, S I 1402, S IV 1405, S IV 1406, Si IV 1403"
    )
    assert windows[0].slit.url.startswith("https://www.lmsal.com/")
    assert windows[0].slit.study is None


def test_eis_sample_values_from_the_registry():
    first, narrow, sit = (w.slit for w in sources.parse_hcr(sample_events("eis"), "EIS"))
    # 3208 seconds shared by 7 rasters; the repeated FeXII is listed once.
    assert (first.mode, first.seconds) == ("raster", pytest.approx(3208 / 7))
    assert first.lines == (
        "FeXV, OIV, SiVII, FeXXIII, FeXVI, SiX, FeXVII, FeXXII, OV, FeXIII, NiXVI, "
        "FeXII, FeXI, CaXV"
    )
    assert first.study == "COMSCI_AR1"
    assert (narrow.mode, narrow.seconds, narrow.study) == ("sit_and_stare", None, "default_study")
    assert (sit.mode, sit.seconds, sit.lines) == (
        "sit_and_stare",
        None,
        "OIV, MgVII, FeXIV, FeXVII, MgVI, FeXXIII",
    )


def test_missing_groups_leave_details_empty_and_keep_the_window():
    events = sample_events("eis")
    for event in events:
        event.pop("groups")
    (window,) = sources.parse_hcr(events[2:], "EIS")
    assert (window.slit.mode, window.slit.seconds, window.slit.lines) == (None, None, None)
    assert window.slit.width == 2  # still known from the record itself


def test_one_eis_raster_wider_than_a_narrow_slit_has_no_mode():
    events = sample_events("eis")[2:]
    events[0] = events[0] | {"xFov": 40}
    (window,) = sources.parse_hcr(events, "EIS")
    # One raster of 3351 seconds: the time per raster is still the observation's length.
    assert (window.slit.width, window.slit.mode) == (40, None)
    assert window.slit.seconds == pytest.approx(3351, abs=1)


def test_the_api_and_csv_only_have_details_for_iris_and_eis():
    assert "slit_distance" in columns("IRIS") and "slit_url" in columns("EIS")
    assert not any(name.startswith("slit_") for name in columns("AIA"))
    row = Observation(instrument="IRIS", status=NOT_OBSERVED, slit_checked=None)
    assert ObservationOut.model_validate(row).slit_checked is None


# Loading results again, with the archive replaced by real sample replies.

HCR_SAMPLES = {"IRIS": SAMPLES / "hcr_iris.json", "EIS": SAMPLES / "hcr_eis.json"}


@pytest.fixture
def archive(monkeypatch):
    """Answers HCR requests from the samples. Set replies[instrument] to bytes or an HTTP status."""

    class Archive:
        def __init__(self):
            self.replies = {}
            self.asked = []

    fake = Archive()

    def urlopen(request, timeout):
        query = parse_qs(urlsplit(request.full_url).query)
        instrument = query["instrument"][0]
        fake.asked.append(instrument)
        reply = fake.replies.get(instrument, HCR_SAMPLES.get(instrument))
        if isinstance(reply, int):
            raise urllib.error.HTTPError(request.full_url, reply, "error", {}, None)
        if isinstance(reply, Path):
            reply = reply.read_bytes()
        return io.BytesIO(reply)

    monkeypatch.setattr(sources.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(sources.time, "sleep", lambda seconds: None)
    sources._hcr_month.cache_clear()
    return fake


@pytest.fixture
def sessions(tmp_path):
    return open_database(tmp_path / "test.db")


def add_flare(session, id, peak, loc=(None, None)):
    session.add(
        Flare(
            id=id,
            flare_start=peak - timedelta(minutes=5),
            flare_peak=peak,
            flare_end=peak + timedelta(minutes=5),
            class_="M1.0",
            class_letter="M",
            class_mag=1.0,
            peak_flux=1e-5,
            hpc_x=loc[0],
            hpc_y=loc[1],
            provisional=False,
        )
    )


def add_result(session, flare_id, code, windows):
    """An old result: what match gives, stored without the slit details."""
    flare = session.get(Flare, flare_id)
    solar = SolarFlare(
        flare.flare_start, flare.flare_peak, flare.flare_end, flare.hpc_x, flare.hpc_y
    )
    result = match(solar, INSTRUMENTS[code].spec, windows)
    fields = {k: getattr(result, k) for k in update.RESULT_FIELDS}
    session.add(Observation(flare_id=flare_id, instrument=code, **fields))


def sample_windows(code):
    events = json.loads(HCR_SAMPLES[code].read_bytes())["Events"]
    return sources.parse_hcr(events, code)


# IRIS sample rasters: the first is centred on (250.6, -495.9), the sit-and-stare on (813.2, 224.0).
FLARES = {
    1: (datetime(2014, 3, 31, 13, 25), (250.0, -495.0)),  # inside the first raster
    2: (datetime(2014, 3, 31, 13, 25), (450.0, -495.0)),  # outside its area, so not observed
    3: (datetime(2014, 3, 31, 19, 0), (816.0, 324.0)),  # near the sit-and-stare point
    4: (datetime(2014, 3, 31, 13, 25), None),  # position unknown
}


def seed(sessions, codes=("IRIS",)):
    with sessions() as session:
        for id, (peak, loc) in FLARES.items():
            add_flare(session, id, peak, loc or (None, None))
        session.flush()
        for id in FLARES:
            for code in codes:
                windows = sample_windows(code) if code in HCR_SAMPLES else []
                add_result(session, id, code, windows)
        session.commit()


def stored(sessions, code="IRIS"):
    with sessions() as session:
        rows = session.scalars(select(Observation).where(Observation.instrument == code))
        return {r.flare_id: r for r in rows}


def test_reload_fills_in_details_and_keeps_every_result(sessions, archive):
    seed(sessions)
    before = {k: (r.status, r.frac_obs, r.observed_rise) for k, r in stored(sessions).items()}
    update.reload_slits(sessions, datetime(2014, 3, 1), datetime(2014, 4, 1))

    rows = stored(sessions)
    assert {k: (r.status, r.frac_obs, r.observed_rise) for k, r in rows.items()} == before
    assert all(r.slit_checked is True for r in rows.values())
    assert rows[1].slit_distance == 0 and rows[1].slit_mode == "raster"
    assert rows[2].slit_distance == pytest.approx(450 - 250.643 - 126.8 / 2, abs=1e-3)
    assert rows[2].status == NOT_OBSERVED
    assert rows[3].slit_mode == "sit_and_stare"
    assert rows[3].slit_distance == pytest.approx(
        math.hypot(816 - 813.2394, 324 - 223.9923 - 119.35 / 2), abs=1e-3
    )
    assert rows[4].slit_distance is None and rows[4].slit_checked is True
    assert rows[1].slit_lines.startswith("C I 1354, C I 1356")
    assert rows[1].slit_seconds == pytest.approx(1084.36, abs=0.01)
    assert rows[3].slit_seconds == pytest.approx(31.23, abs=0.01)


def test_reload_leaves_other_instruments_alone(sessions, archive):
    seed(sessions, codes=("IRIS", "AIA"))
    update.reload_slits(sessions, datetime(2014, 3, 1), datetime(2014, 4, 1))
    assert all(r.slit_checked is None for r in stored(sessions, "AIA").values())
    assert "AIA" not in archive.asked


def test_reload_is_quiet_for_results_that_are_done(sessions, archive):
    seed(sessions)
    update.reload_slits(sessions, datetime(2014, 3, 1), datetime(2014, 4, 1))
    archive.asked.clear()
    update.reload_slits(sessions, datetime(2014, 3, 1), datetime(2014, 4, 1))
    assert archive.asked == []


def test_an_archive_failure_keeps_the_result_untouched(sessions, archive):
    seed(sessions)
    archive.replies["IRIS"] = 503
    update.reload_slits(sessions, datetime(2014, 3, 1), datetime(2014, 4, 1))
    assert all(
        r.slit_checked is None and r.slit_distance is None for r in stored(sessions).values()
    )


def test_an_archive_with_nothing_keeps_the_result_untouched(sessions, archive):
    seed(sessions)
    archive.replies["IRIS"] = b'{"Events": []}'
    update.reload_slits(sessions, datetime(2014, 3, 1), datetime(2014, 4, 1))
    assert all(r.slit_checked is None for r in stored(sessions).values())


def test_a_refusal_stops_and_a_second_run_carries_on(sessions, archive):
    seed(sessions)
    archive.replies["IRIS"] = 403
    update.reload_slits(sessions, datetime(2014, 3, 1), datetime(2014, 4, 1))
    assert all(r.slit_checked is None for r in stored(sessions).values())

    archive.replies.clear()  # the archive is allowed again
    update.reload_slits(sessions, datetime(2014, 3, 1), datetime(2014, 4, 1))
    assert all(r.slit_checked is True for r in stored(sessions).values())


def test_results_that_were_not_operating_need_no_request(sessions, archive):
    with sessions() as session:
        add_flare(session, 9, datetime(2012, 6, 1, 12))
        session.flush()
        session.add(Observation(flare_id=9, instrument="IRIS", status=NOT_OPERATIONAL))
        session.commit()
    update.reload_slits(sessions, datetime(2012, 1, 1), datetime(2012, 12, 31))
    assert archive.asked == []
    assert stored(sessions)[9].slit_checked is True
