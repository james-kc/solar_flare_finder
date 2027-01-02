"""STIX on the website, the API and the CSV. Uses its own flares, removed afterwards."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.pipeline.build_flare_list import flare_row
from solar_flare_finder.storage.models import Flare, Observation
from solar_flare_finder.web import app as app_module
from solar_flare_finder.web.app import app, sessions

client = TestClient(app)
DAY = datetime(2024, 3, 1, 12)
PEAK = DAY
IDS = (9001, 9002, 9003, 9004)
HIDDEN_DAY = "2024-03-03"  # the day of flare 9004, hidden from STIX


@pytest.fixture(scope="module", autouse=True)
def stix_flares():
    """One listed flare, one unknown, one before STIX began and one hidden from STIX."""
    peaks = {
        9001: DAY,
        9002: DAY + timedelta(days=1),
        9003: datetime(2020, 6, 1, 12),
        9004: DAY + timedelta(days=2),
    }
    with sessions() as session:
        for id, peak in peaks.items():
            row = flare_row(
                id, peak - timedelta(minutes=10), peak, peak + timedelta(minutes=10), "C2.0", 2e-6
            )
            session.add(Flare(**row))
        session.flush()
        session.add(
            Observation(flare_id=9001, instrument="STIX", status="unknown", flare_flag=True)
        )
        session.add(
            Observation(flare_id=9002, instrument="STIX", status="unknown", flare_flag=False)
        )
        session.add(Observation(flare_id=9003, instrument="STIX", status="not_operational"))
        session.add(
            Observation(
                flare_id=9004, instrument="STIX", status="unknown", flare_flag=False, hidden=True
            )
        )
        session.commit()
    yield
    with sessions() as session:
        session.query(Observation).filter(Observation.flare_id.in_(IDS)).delete()
        session.query(Flare).filter(Flare.id.in_(IDS)).delete()
        session.commit()


def test_the_flare_list_is_its_own_filter_group_and_never_coverage():
    page = client.get("/?start=2024-03-01&end=2024-03-02").text
    assert "<legend>In a flare list</legend>" in page
    assert 'value="STIX"' in page  # in the chips, in its own group
    assert "STIX picks flares in its flare list" in page
    # Its coverage note does not promise a share.
    assert "and STIX, which gives no share of the flare" in page


def test_the_table_shows_listed_unknown_and_never_a_dash_for_stix():
    page = client.get("/?start=2024-03-01&end=2024-03-02&sort=-peak").text
    assert '<th scope="col" class="result"><a class="sort" href="/?' in page and ">STIX<" in page
    assert (
        '<span class="v listed">listed<span class="hidden">, in the STIX flare list</span></span>'
        in page
    )
    assert (
        '<span class="v unknown" title="Unknown">?<span class="hidden">unknown</span></span>'
        in page
    )
    assert '<span class="hidden">, in the STIX flare list</span></span>' in page


def test_a_listed_flare_matches_the_filter_and_a_share_is_never_applied():
    everything = client.get("/api/flares?observed_by=STIX&start=2024-03-01&end=2024-03-02").json()
    assert [f["id"] for f in everything["flares"]] == [9001]
    covered = client.get(
        "/api/flares?observed_by=STIX&min_coverage=99&start=2024-03-01&end=2024-03-02"
    )
    assert covered.json()["total"] == 1  # the list gives no share, so the minimum cannot exclude it


def test_api_results_use_the_listed_status_and_no_share():
    status = client.get("/api/flares/9001").json()["observations"]
    (stix,) = [o for o in status if o["instrument"] == "STIX"]
    assert stix["status"] == "listed" and stix["frac_obs"] is None and stix["images"] is None


def test_csv_has_the_stix_columns():
    header, *rows = client.get("/flares.csv?start=2024-03-01&end=2024-03-02").text.splitlines()
    columns = header.split(",")
    assert columns.index("STIX_status") >= 0
    by_id = {r.split(",")[0]: r.split(",") for r in rows}
    assert by_id["9001"][columns.index("STIX_status")] == "listed"
    assert by_id["9002"][columns.index("STIX_status")] == "unknown"


def test_flare_page_says_from_flare_lists_not_who_was_observing():
    page = client.get("/flares/9001").text
    assert "<h2>From flare lists</h2>" in page
    assert "in the STIX flare list" in page
    assert '<span class="name">STIX</span>' not in page
    assert 'class="name">STIX' not in page


def test_best_observed_tags_listed_flares_but_does_not_count_stix():
    with sessions() as session:
        flare = session.get(Flare, 9001)
        row = app_module.ranked(flare)
        assert row["listed"] == ["STIX"]
        # Nothing else was checked for this flare, so the count is "at least", as before.
        assert row["names"] == [] and row["at_least"] is True
    assert "also in the STIX flare list" in client.get("/best/all").text


def test_the_api_describes_detections_only():
    reply = client.get("/api/instruments").json()
    stix = next(i for i in reply if i["code"] == "STIX")
    assert stix["detections_only"] is True
    assert stix["operational_start"].startswith("2020-06-07")
    assert all(i["detections_only"] is False for i in reply if i["code"] != "STIX")


def test_the_recheck_marker_is_shown_nowhere_and_rhessi_note_stays_rhessi():
    from solar_flare_finder.storage.models import UpdateRun

    with sessions() as session:
        session.add(UpdateRun(source="STIX list", last_attempt=PEAK, last_success=PEAK))
        session.commit()
    try:
        about = client.get("/about").text
        assert "STIX list" not in about
        codes = [i["code"] for i in client.get("/api/instruments").json()]
        assert "STIX list" not in codes and codes == list(INSTRUMENTS)
        assert "in the RHESSI flare list" not in client.get("/flares/9001").text
    finally:
        with sessions() as session:
            session.query(UpdateRun).filter(UpdateRun.source == "STIX list").delete()
            session.commit()


def test_the_table_and_key_show_hidden_from_stix_with_words_for_screen_readers():
    page = client.get(f"/?start={HIDDEN_DAY}&end={HIDDEN_DAY}&sort=-peak").text
    assert '<span class="v stix-hidden">hidden<span class="hidden"> from STIX</span></span>' in page
    key = client.get("/?start=2024-03-01&end=2024-03-03").text
    assert (
        '<span class="v stix-hidden">hidden</span> behind the Sun as seen from Solar Orbiter' in key
    )


def test_api_csv_and_flare_page_use_hidden_and_never_a_share():
    (stix,) = [
        o
        for o in client.get("/api/flares/9004").json()["observations"]
        if o["instrument"] == "STIX"
    ]
    assert stix["status"] == "hidden" and stix["frac_obs"] is None
    header, *rows = client.get(f"/flares.csv?start={HIDDEN_DAY}&end={HIDDEN_DAY}").text.splitlines()
    columns = header.split(",")
    by_id = {r.split(",")[0]: r.split(",") for r in rows}
    assert by_id["9004"][columns.index("STIX_status")] == "hidden"
    page = client.get("/flares/9004").text
    assert "<dd>hidden from STIX</dd>" in page
    assert "on the far side of the Sun as seen from Solar Orbiter" in page


def test_a_hidden_flare_is_not_observed_by_stix_and_sorts_with_the_unseen():
    found = client.get(f"/api/flares?observed_by=STIX&start={HIDDEN_DAY}&end={HIDDEN_DAY}").json()
    assert found["total"] == 0  # observed_by=STIX means listed only
    # Sorted by STIX, hidden flares come before listed ones, and unknown ones last.
    page = client.get(f"/?start=2024-03-01&end={HIDDEN_DAY}&sort=STIX").text
    assert page.index("/flares/9004") < page.index("/flares/9001") < page.index("/flares/9002")
