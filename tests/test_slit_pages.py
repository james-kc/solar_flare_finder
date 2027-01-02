"""Showing and searching slit details on the flare page, the search page, the API and the CSV."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from solar_flare_finder.pipeline.build_flare_list import flare_row
from solar_flare_finder.storage.models import Flare, Observation
from solar_flare_finder.web.app import app, sessions

client = TestClient(app)
PEAK = datetime(2014, 3, 31, 19, 0)
LINES = ", ".join(f"Line {n}" for n in range(35))


def observed(flare_id, instrument, **slit):
    return Observation(flare_id=flare_id, instrument=instrument, status="observed", **slit)


@pytest.fixture(scope="module", autouse=True)
def slits():
    """Made-up flares with slit details in every state, removed again afterwards."""
    ids = range(501, 507)
    ends = PEAK - timedelta(minutes=5), PEAK, PEAK + timedelta(minutes=20)
    rows = [
        # inside the raster, 35 lines, an https link
        observed(
            501,
            "IRIS",
            slit_checked=True,
            slit_distance=0,
            slit_mode="raster",
            slit_seconds=40,
            slit_lines=LINES,
            slit_url="https://example.org/a",
        ),
        # a sit-and-stare 14 arcsec away, with a link that must not be used
        observed(
            502,
            "IRIS",
            slit_checked=True,
            slit_distance=14,
            slit_mode="sit_and_stare",
            slit_seconds=2.5,
            slit_lines="Mg II k 2796",
            slit_url="javascript:alert(1)",
        ),
        # stored before the details existed
        observed(503, "IRIS", slit_checked=None),
        # checked, but the distance is unknown
        observed(504, "IRIS", slit_checked=True, slit_distance=None),
        # both IRIS and EIS, 5 and 8 arcsec
        observed(505, "IRIS", slit_checked=True, slit_distance=5, slit_mode="raster"),
        observed(
            505,
            "EIS",
            slit_checked=True,
            slit_distance=8,
            slit_mode=None,
            slit_study="Fe XII study",
            slit_lines="Fe XII 195, Fe XV 284",
        ),
        # EIS only, mode not known
        observed(506, "EIS", slit_checked=True, slit_distance=3, slit_mode=None),
    ]
    with sessions() as session:
        for i, flare_id in enumerate(ids):
            session.add(Flare(**flare_row(flare_id, *ends, "C3.4", 3.4e-6)))
        session.flush()
        session.add_all(rows)
        session.commit()
    yield
    with sessions() as session:
        session.query(Observation).filter(Observation.flare_id.in_(ids)).delete()
        session.query(Flare).filter(Flare.id.in_(ids)).delete()
        session.commit()


def ids(query):
    return sorted(f["id"] for f in client.get(f"/api/flares?{query}").json()["flares"])


def test_distance_filter_uses_known_distances_only():
    assert ids("observed_by=IRIS&max_slit_distance=10") == [501, 505]
    assert ids("observed_by=IRIS&max_slit_distance=0") == [501]
    # Blank means no filter, and 0 means inside the raster, so they must differ.
    assert ids("observed_by=IRIS&max_slit_distance=") == [501, 502, 503, 504, 505]
    assert ids("observed_by=IRIS&max_slit_distance=14") == [501, 502, 505]


def test_distance_filter_applies_to_each_chosen_instrument():
    assert ids("observed_by=IRIS&observed_by=EIS&max_slit_distance=10") == [505]
    assert ids("observed_by=IRIS&observed_by=EIS&max_slit_distance=6") == []


def test_distance_filter_is_ignored_without_iris_or_eis():
    assert ids("observed_by=RHESSI&max_slit_distance=0") == ids("observed_by=RHESSI")
    page = client.get("/?observed_by=RHESSI&max_slit_distance=0")
    assert "Choose IRIS or EIS to use this filter." in page.text
    assert "The greatest slit distance is ignored" in page.text


@pytest.mark.parametrize("value", ["inf", "nan", "-1", "1e9", "1e400", "x"])
def test_distance_filter_rejects_bad_values(value):
    assert client.get(f"/api/flares?max_slit_distance={value}").status_code == 422
    page = client.get(f"/?observed_by=IRIS&max_slit_distance={value}")
    assert page.status_code == 422 and 'role="alert"' in page.text


def test_search_page_keeps_the_distance_in_links():
    page = client.get("/?observed_by=IRIS&max_slit_distance=10")
    assert 'value="10"' in page.text
    assert "max_slit_distance=10" in page.text


def test_csv_filters_by_distance():
    text = client.get("/flares.csv?observed_by=IRIS&max_slit_distance=10").text
    assert text.count("\n") == 3  # header and two flares


def test_flare_page_says_what_each_state_means():
    text = client.get("/flares/501").text
    assert "inside the raster" in text and "Time per raster" in text
    assert "<summary>35 lines</summary>" in text
    assert 'href="https://example.org/a"' in text

    text = client.get("/flares/502").text
    assert "14″ away" in text and "Time per exposure" in text and "Sit-and-stare" in text
    assert "javascript" not in text

    text = client.get("/flares/503").text
    assert "not loaded yet" in text
    text = client.get("/flares/504").text
    assert "unknown" in text and "not loaded yet" not in text

    text = client.get("/flares/505").text
    assert "Fe XII study" in text and "5″ away" in text and "8″ away" in text


def test_unknown_mode_is_said_plainly():
    text = client.get("/flares/506").text
    assert "Raster and slit" in text and ">unknown<" in text
