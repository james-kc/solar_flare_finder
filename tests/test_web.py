import re
from datetime import datetime, timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.instruments.base import NoData
from solar_flare_finder.pipeline import light_curves
from solar_flare_finder.pipeline.build_flare_list import flare_row
from solar_flare_finder.storage.models import Flare, Observation, ObservationWindow, UpdateRun
from solar_flare_finder.web import app as app_module
from solar_flare_finder.web import filters
from solar_flare_finder.web.app import app, downloads, sessions

client = TestClient(app)
PEAK = datetime(2013, 11, 9, 6, 32)


@pytest.fixture(scope="module", autouse=True)
def data():
    with sessions() as session:
        for id, class_, flux, iris in ((1, "C3.4", 3.4e-6, 0.6), (2, "M1.0", 1e-5, 0.2)):
            ends = PEAK - timedelta(minutes=12), PEAK, PEAK + timedelta(minutes=9)
            session.add(Flare(**flare_row(id, *ends, class_, flux)))
            session.flush()
            session.add(
                Observation(flare_id=id, instrument="IRIS", status="observed", frac_obs=iris)
            )
            session.add(Observation(flare_id=id, instrument="XRT", status="observed"))
            session.add(ObservationWindow(flare_id=id, instrument="IRIS", start=PEAK, end=ends[2]))
        session.commit()


def total(query):
    return client.get(f"/api/flares?{query}").json()["total"]


def test_filters():
    assert total("") == 2
    assert total("min_class=M1") == 1
    assert total("end=2013-11-09&start=2013-11-09") == 2
    assert total("end=2013-11-08") == 0
    assert total("observed_by=IRIS&observed_by=XRT") == 2
    assert total("observed_by=IRIS&observed_by=XRT&min_coverage=50") == 1
    assert total("observed_by=IRIS&observed_by=EIS") == 0


def test_rise_coverage():
    ends = PEAK - timedelta(minutes=12), PEAK, PEAK + timedelta(minutes=9)
    # 21 was seen only in its fall. 22 was seen in its rise by IRIS and XRT.
    results = {
        21: (dict(frac_obs=0.4, frac_obs_rise=0.0), dict(observed_rise=False)),
        22: (dict(frac_obs=0.4, frac_obs_rise=0.5), dict(observed_rise=True)),
    }
    try:
        with sessions() as session:
            for id, (iris, xrt) in results.items():
                session.add(Flare(**flare_row(id, *ends, "M2.0", 2e-5)))
                session.flush()
                session.add(Observation(flare_id=id, instrument="IRIS", status="observed", **iris))
                session.add(Observation(flare_id=id, instrument="XRT", status="observed", **xrt))
            session.commit()
        both = "observed_by=IRIS&observed_by=XRT"
        # The fixture's flares 1 and 2 have no rise results, so they are left out once it is set.
        assert order(both)[:2] == [22, 21] and 21 in order(f"{both}&min_rise_coverage=0")
        assert order(f"{both}&min_rise_coverage=0") == order(both)
        assert order(f"{both}&min_rise_coverage=") == order(both)
        assert order(f"{both}&min_rise_coverage=1") == [22]
        assert order("observed_by=IRIS&min_rise_coverage=50") == [22]
        assert order("observed_by=IRIS&min_rise_coverage=51") == []
        assert order("observed_by=XRT&min_rise_coverage=100") == [22]
        assert order(f"{both}&min_rise_coverage=1&min_coverage=90") == []
        assert "\n22," in client.get(f"/flares.csv?{both}&min_rise_coverage=1").text
        assert "\n21," not in client.get(f"/flares.csv?{both}&min_rise_coverage=1").text
        page = client.get(f"/?{both}&min_rise_coverage=1").text
        assert 'value="1"' in page and "min_rise_coverage=1" in page  # sort links keep it
        assert client.get("/?min_rise_coverage=101").status_code == 422
    finally:
        with sessions() as session:
            for id in results:
                session.delete(session.get(Flare, id))
            session.commit()


@pytest.mark.parametrize(
    "query",
    ["min_class=Q1", "min_class=Mx", "observed_by=HST", "start=x", "position=x", "end=9999-12-31"],
)
def test_bad_input(query):
    assert client.get(f"/api/flares?{query}").status_code == 422
    page = client.get(f"/?{query}")
    assert page.status_code == 422 and 'role="alert"' in page.text


def test_position():
    places = ((479, 0, "HEK"), (0, -480, "SWPC"), (600, 600, "XRS"), (1500, 0, "XRS"))
    places += ((0, 470, "RHESSI"),)
    with sessions() as session:
        for id, (x, y, source) in enumerate(places, 11):
            row = flare_row(id, PEAK, PEAK, None, "C1.0", 1e-6)
            session.add(Flare(**row | {"hpc_x": x, "hpc_y": y, "position_source": source}))
        session.commit()
    try:
        found = {p: sorted(order(f"position={p}")) for p in ("centre", "middle", "limb")}
        assert found == {"centre": [11, 15], "middle": [12], "limb": [13, 14]}
        assert sorted(order("exclude_approximate=1")) == [11, 12, 15]
        assert total("position=limb&exclude_approximate=1") == 0 and total("position=") == 7
        assert "(RHESSI)" in client.get("/flares/15").text
        assert client.get("/api/flares/15").json()["position_source"] == "RHESSI"
        assert ",RHESSI," in client.get("/flares.csv?position=centre").text
        assert len(client.get("/flares.csv?position=limb").text.splitlines()) == 3
        page = client.get("/?position=limb&min_class=C1").text
        assert "2 more flares match" in page and 'value="limb" checked' in page
        assert "position=limb&amp;min_class=C1&amp;sort=-class" in page  # the headings keep it
        assert "1 more flare matches" in client.get("/?position=limb&min_class=M1").text
        page = client.get("/?exclude_approximate=false").text
        assert 'value="1" checked' not in page and "no known position" not in page
    finally:
        with sessions() as session:
            for id in range(11, 16):
                session.delete(session.get(Flare, id))
            session.commit()


def order(query):
    return [f["id"] for f in client.get(f"/api/flares?{query}").json()["flares"]]


def test_sort():
    assert order("sort=class") == [1, 2] and order("sort=-class") == [2, 1]
    assert order("sort=IRIS") == [2, 1] and order("sort=-IRIS") == [1, 2]
    rows = client.get("/flares.csv?sort=-class").text.splitlines()[1:]
    assert [r.split(",")[0] for r in rows] == ["2", "1"]
    assert client.get("/?sort=nonsense").status_code == 422


def test_unknown_results_sort_last_both_ways():
    with sessions() as session:
        for id, status, fraction in ((1, "unknown", None), (2, "not_observed", 0)):
            session.add(
                Observation(flare_id=id, instrument="FERMI", status=status, frac_obs=fraction)
            )
        session.commit()
    assert order("sort=FERMI") == order("sort=-FERMI") == [2, 1]


def test_snapshot_instruments_sort_by_number_of_images():
    results = (  # oldest first
        (21, "observed", 12),
        (22, "observed", 1),
        (23, "observed", 1),
        (24, "not_observed", None),
        (25, "observed", None),
        (26, "unknown", None),
    )
    with sessions() as session:
        for id, status, images in results:
            peak = PEAK + timedelta(days=id)
            session.add(Flare(**flare_row(id, peak, peak, None, "C1.0", 1e-6)))
            session.flush()
            session.add(Observation(flare_id=id, instrument="EIT", status=status, images=images))
        session.commit()
    try:  # flares 1 and 2 are not checked yet
        assert order("sort=-EIT") == [21, 23, 22, 25, 24, 26, 2, 1]
        assert order("sort=EIT") == [24, 25, 23, 22, 21, 26, 2, 1]
    finally:
        with sessions() as session:
            for id, *_ in results:
                session.delete(session.get(Flare, id))
            session.commit()


def test_heading_reverses_and_keeps_the_search():
    page = client.get("/?min_class=C1&sort=-IRIS").text
    assert "min_class=C1&amp;sort=IRIS#results" in page and 'aria-sort="descending"' in page


def test_pages_keep_the_search(monkeypatch):
    monkeypatch.setattr(app_module, "PAGE_SIZE", 1)
    page = client.get("/?min_class=C1&observed_by=IRIS&page=9").text  # past the end
    assert "min_class=C1&amp;observed_by=IRIS&page=1#results" in page
    assert 'aria-current="page">2</a>' in page and ">Next<" not in page
    assert "Go to page" not in page  # only for long lists


@pytest.fixture
def sdo():
    """Flare 1 with a different result for each of SDO's instruments but ESP, which has none."""
    results = (("AIA", "observed", 0.9), ("HMI", "not_observed", 0), ("MEGSB", "unknown", None))
    with sessions() as session:
        flare = session.get(Flare, 1)
        added = [
            Observation(flare_id=1, instrument=code, status=status, frac_obs=fraction)
            for code, status, fraction in (*results, ("MEGSA", "observed", 1))
        ]
        flare.observations += added
        session.commit()
        yield
        for observation in added:
            session.delete(observation)
        session.commit()


def headings(page):
    """The text of each column heading, without the arrows and the hidden words."""
    head = re.search("<thead>.*</thead>", page, re.S)[0]
    head = re.sub(r"<span.*?</span>", "", head)
    return [re.sub("<.*?>", "", h).strip() for h in re.findall("<th .*?</th>", head, re.S)]


def test_closed_missions_count_their_instruments(sdo):
    page = client.get("/").text
    assert headings(page) == [
        "Peak (UTC)",
        "Class",
        "RHESSI",
        "FERMI",
        "SDO",
        "Hinode",
        "IRIS",
        "EIT",
    ]
    assert (
        "2 of 5: AIA observed, HMI not observed, MEGSA observed, MEGSB unknown, "
        "ESP not checked yet</span>" in page
    )
    assert "1 of 3: EIS not checked yet, XRT observed, SOT not checked yet</span>" in page


def test_stored_not_operational_is_kept_when_the_dates_change(sdo):
    with sessions() as session:
        session.scalars(
            select(Observation).filter_by(flare_id=1, instrument="MEGSB")
        ).one().status = "not_operational"
        session.commit()
    assert "MEGSB not operating" in client.get("/").text
    assert client.get("/?open=SDO").text.count('<td class="off">') == 1


def test_stopped_instruments_still_count():
    with sessions() as session:
        peak = datetime(2016, 1, 5)
        times = peak - timedelta(minutes=5), peak, peak + timedelta(minutes=5)
        session.add(Flare(**flare_row(4, *times, "C1.0", 1e-6)))
        session.flush()
        session.add(Observation(flare_id=4, instrument="AIA", status="observed", frac_obs=1))
        session.commit()
    try:
        page = client.get("/?start=2016-01-01").text
        assert "1 of 5: AIA observed, HMI not checked yet, MEGSA not operating," in page
        opened = client.get("/?start=2016-01-01&open=SDO").text
        assert "MEGSA" in headings(opened)
        # A phone names it too, rather than leaving it out.
        assert '<span class="short">MEGSA</span><span class="hidden">not operating' in page
    finally:
        with sessions() as session:
            session.delete(session.get(Flare, 4))
            session.commit()


@pytest.mark.parametrize(
    ("year", "missions"),
    [
        (1995, []),
        (1999, ["EIT"]),
        (2005, ["RHESSI", "EIT"]),
        (2009, ["RHESSI", "FERMI", "Hinode", "EIT"]),
        (2012, ["RHESSI", "FERMI", "SDO", "Hinode", "EIT"]),
        (2020, ["FERMI", "SDO", "Hinode", "IRIS", "EIT"]),
    ],
)
def test_missions_are_hidden_by_operating_dates(year, missions):
    with sessions() as session:  # with no results loaded
        session.add(Flare(**flare_row(5, *[datetime(year, 6, 1)] * 2, None, "C1.0", 1e-6)))
        session.commit()
    try:
        page = client.get(f"/?start={year}-06-01&end={year}-06-01").text
        assert headings(page)[2:] == missions
        assert ("No instrument listed here was operating" in page) == (not missions)
        assert ("not checked yet</td>" in page) == bool(missions)
    finally:
        with sessions() as session:
            session.delete(session.get(Flare, 5))
            session.commit()


def test_missions_open_together_and_stay_open(monkeypatch):
    monkeypatch.setattr(app_module, "PAGE_SIZE", 1)
    page = client.get("/?min_class=C1&open=SDO&open=Hinode&open=Nonsense&page=2").text
    sdo, hinode = ["AIA", "HMI", "MEGSA", "MEGSB", "ESP"], ["EIS", "XRT", "SOT"]
    assert headings(page)[2:] == ["RHESSI", "FERMI", "SDO", "Hinode", "IRIS", "EIT", *sdo, *hinode]
    both = "min_class=C1&amp;open=SDO&amp;open=Hinode"
    assert f"/?{both}&page=1#results" in page  # another page
    assert f"/?{both}&amp;sort=-AIA#results" in page  # an instrument's heading sorts by it
    assert "/?min_class=M1&amp;open=SDO&amp;open=Hinode" in page  # another class
    form = page[page.index("<form") : page.index("</form>")]
    assert re.findall('type="hidden" name="open" value="(.*?)"', form) == ["SDO", "Hinode"]
    # Closing one leaves the other open, on the same page.
    assert "/?min_class=C1&amp;open=Hinode&amp;page=2#results" in page


def test_filtering_by_an_instrument_opens_its_mission():
    page = client.get("/?observed_by=XRT").text
    assert headings(page)[-3:] == ["EIS", "XRT", "SOT"] and "AIA" not in headings(page)
    assert "open=Hinode" not in page  # so it closes again without the filter


def test_number_of_images():
    with sessions() as session:  # flare 2 keeps its result from before images were counted
        xrt = select(Observation).filter_by(flare_id=1, instrument="XRT")
        session.scalars(xrt).one().images = 214
        session.commit()
    try:
        page = client.get("/?open=Hinode").text
        assert '>214<span class="hidden"> images</span></span>' in page
        assert page.count('style="--shade:30%">yes</span>') == 1
        page = client.get("/flares/1").text
        assert '<span class="amount">214<span class="hidden"> images</span></span>' in page
        assert '<td>214<span class="hidden"> images</span></td>' in page
        page = client.get("/flares/2").text
        assert '<span class="amount">yes</span>' in page and "<td>yes</td>" in page
        observations = client.get("/api/flares/1").json()["observations"]
        images = {o["instrument"]: o["images"] for o in observations}
        assert images["XRT"] == 214 and images["IRIS"] is None
        header, *rows = client.get("/flares.csv?sort=class").text.splitlines()
        column = header.split(",").index("XRT_images")
        assert [r.split(",")[column] for r in rows] == ["214", ""]
    finally:
        with sessions() as session:
            session.scalars(xrt).one().images = None
            session.commit()


def image_times(*periods, instrument="XRT"):
    """What flare 1's page says when these are the periods with images, in minutes from the peak."""
    times = [[PEAK + timedelta(minutes=m) for m in period] for period in periods]
    with sessions() as session:
        added = [
            ObservationWindow(flare_id=1, instrument=instrument, start=start, end=end)
            for start, end in times
        ]
        session.add_all(added)
        session.commit()
        try:
            page = client.get("/flares/1").text
        finally:
            for window in added:
                session.delete(window)
            session.commit()
    found = re.search(rf"<dt>{instrument}</dt>\s*<dd>(.*?)</dd>", page, re.DOTALL)
    return " ".join(re.sub("<(?!/?strong)[^>]*>", "", found[1]).split()) if found else None


@pytest.mark.parametrize(
    "periods, text",
    [
        # Stored in any order. One image lasts a moment, so it has one time and not a range.
        (
            [(5, 8), (-10, -9.99), (-6, -3)],
            "06:22, <strong>06:26 to 06:29 (closest to the peak, 3 minutes before)</strong>, "
            "06:37 to 06:40",
        ),
        ([(1.5, 1.51)], "<strong>06:33 (closest to the peak, 1 minute after)</strong>"),
        (
            [(0.5, 0.51)],
            "<strong>06:32 (closest to the peak, less than a minute after)</strong>",
        ),
        ([(-12, -9), (-2, 4)], "06:20 to 06:23, <strong>06:30 to 06:36 (covers the peak)</strong>"),
        # Another day than the peak's needs its date.
        (
            [(-400, -390)],
            "<strong>2013-11-08 23:52 to 00:02 (closest to the peak, 390 minutes before)</strong>",
        ),
        (
            [(-500, -499.99), (-450, -440), (0, 1050)],
            "2013-11-08 22:12, 2013-11-08 23:02 to 23:12, "
            "<strong>06:32 to 2013-11-10 00:02 (covers the peak)</strong>",
        ),
    ],
)
def test_image_times(periods, text):
    assert image_times(*periods) == text


def test_image_times_are_only_for_separate_images():
    assert image_times((-2, 4), instrument="IRIS") is None
    assert "When images were taken" not in client.get("/flares/1").text  # none are stored


def test_blank_form_shows_everything():
    page = client.get("/?start=&end=&min_class=&min_coverage=")
    assert page.status_code == 200 and "2 flares" in page.text


def test_input_is_escaped():
    assert "<script>x" not in client.get("/?min_class=<script>x").text
    assert '"x' not in client.get("/flares/1", headers={"referer": 'http://a/?q="x'}).text


def test_csv():
    header, *rows = client.get("/flares.csv?observed_by=IRIS").text.splitlines()
    assert len(rows) == 2
    by_id = {r.split(",")[0]: dict(zip(header.split(","), r.split(","))) for r in rows}
    assert by_id["1"]["IRIS_frac_obs"] == "0.6"
    assert all(len(r.split(",")) == len(header.split(",")) for r in rows)


@pytest.mark.parametrize(
    "path", ["/", "/best", "/best/all", "/flares/1", "/about", "/api/flares/1", "/api/instruments"]
)
def test_pages(path):
    assert client.get(path).status_code == 200


def test_light_curves_are_downloaded_once(monkeypatch):
    calls = []

    def goes(day, satellite):
        calls.append(satellite)
        return day, [(np.arange(86400), np.arange(1, 86401))] * 2

    def missing(day):
        raise NoData("none")

    monkeypatch.setattr(light_curves, "goes_day", goes)
    monkeypatch.setattr(light_curves, "rhessi_day", missing)
    monkeypatch.setattr(light_curves, "eve_day", missing)
    with sessions() as session:
        session.get(Flare, 1).satellite = 15
        session.commit()
    first, second = (client.get("/api/flares/1/lightcurve") for _ in range(2))
    assert first.json() == second.json() and calls == [15]
    long, short, rhessi, *_ = first.json()["series"]
    assert long["seconds"][-1] == pytest.approx(1512, abs=2) and rhessi["problem"] == "no data"


def test_only_two_downloads_at_once():
    assert downloads.acquire(blocking=False) and downloads.acquire(blocking=False)
    try:
        reply = client.get("/api/flares/2/lightcurve")
    finally:
        downloads.release(2)
    assert reply.status_code == 503 and reply.headers["Retry-After"]


def test_rows_line_up_with_the_graph():
    page = client.get("/flares/1").text
    # The graph runs from 06:17:54 to 06:43:06, so the 06:32 peak is 55.952% along.
    peak = 'data-start="1383978720.0" data-end="1383978720.0" style="left:55.952%;width:0.0%"'
    assert f'class="mark" {peak}' in page and page.count('class="mark"') == 3
    assert 'style="left:55.952%;width:35.714%"' in page  # IRIS, from the peak to the end


def test_unchecked_flares_and_the_way_back():
    with sessions() as session:
        times = (PEAK - timedelta(days=9), PEAK - timedelta(days=8), None)
        session.add(Flare(**flare_row(3, *times, "B1.0", 1e-7)))
        session.commit()
    assert "not checked yet" in client.get("/?end=2013-11-02").text
    page = client.get("/flares/3", headers={"referer": "http://site/?sort=class&page=2"}).text
    assert 'href="/?sort=class&amp;page=2"' in page and page.count('class="mark"') == 2
    with sessions() as session:
        session.delete(session.get(Flare, 3))
        session.commit()


@pytest.fixture
def ranking():
    """Flares from best to worst, by id. All but the last are checked."""
    flares = (  # class, and the instruments that observed it
        (39, "C1.0", ("AIA", "MEGSA", "ESP", "XRT")),
        (38, "X1.0", ("AIA", "HMI")),
        (37, "C2.0", ("AIA", "ESP")),
        (36, "B9.0", ("AIA", "HMI")),
        (35, "M1.0", ()),
        (34, "X9.0", None),
    )
    start, end = PEAK - timedelta(minutes=10), PEAK + timedelta(minutes=10)
    windows = {"XRT": (PEAK, PEAK + timedelta(minutes=8))}  # the others cover the whole flare
    with sessions() as session:
        for id, class_, observed in flares:
            flux = filters.class_flux(class_)
            session.add(Flare(**flare_row(id, start, PEAK, end, class_, flux)))
            session.flush()
            for code in INSTRUMENTS if observed is not None else ():
                status = "observed" if code in observed else "not_observed"
                session.add(Observation(flare_id=id, instrument=code, status=status))
            for code in observed or ():
                a, b = windows.get(code, (start, end))
                session.add(ObservationWindow(flare_id=id, instrument=code, start=a, end=b))
        session.commit()
    yield
    with sessions() as session:
        for id, *_ in flares:
            session.delete(session.get(Flare, id))
        session.commit()


def ranked(address):
    """The flares made for this, in the order of the page."""
    ids = re.findall(r'href="/flares/(\d+)"', client.get(address).text)
    return [int(id) for id in ids if int(id) > 30]


def test_best_observed_order(ranking, monkeypatch):
    assert ranked("/best") == [39, 38, 37, 35]  # C class and above
    assert ranked("/best/all") == [39, 38, 37, 36, 35]
    monkeypatch.setattr(app_module, "TOP", 2)
    monkeypatch.setattr(app_module, "PAGE_SIZE", 1)
    assert ranked("/best") == [39, 38]
    assert ranked("/best/all?page=2") == [38] and ranked("/best/all?page=99") == [35]
    page = client.get("/best/all?page=2&detailed=1").text
    assert 'href="/best/all?detailed=1&page=3#results"' in page
    assert 'href="/best/all?page=2">Simple view' in page and '<td class="rank">2</td>' in page


def test_best_observed_views(ranking):
    simple, detailed = (client.get(f"/best/all{q}").text for q in ("", "?detailed=1"))
    assert 'href="/best/all?detailed=1">Detailed view' in simple
    assert "<td><b>4</b> instruments</td>" in simple and "<small>none</small>" in simple
    assert "<span>AIA</span> <span>MEGSA</span> <span>ESP</span> <span>XRT</span>" in simple
    assert 'left:50.0%;width:40.0%">all 4 at once</i>' in simple
    assert detailed.count('class="lane"') >= 10


def test_missing_results_make_it_at_least(ranking):
    with sessions() as session:
        for id, code in ((38, "EIS"), (35, "EIS")):
            result = session.get(Flare, id).results[code]
            result.status = "unknown"
        session.commit()
    page = client.get("/best").text
    assert "<td><b>4</b>" in page  # nothing is missing for flare 39
    assert "<small>at least</small> <b>2</b>" in page and "<small>unknown</small>" in page


def test_way_back_to_best_observed():
    page = client.get("/flares/1", headers={"referer": "http://site/best/all?page=2"}).text
    assert 'href="/best/all?page=2">Back to best observed' in page
    page = client.get("/flares/1", headers={"referer": "http://site/about?a=1"}).text
    assert 'href="/">Back to search' in page


def test_flare_page_is_not_shared_and_survives_a_bad_referer():
    reply = client.get("/flares/1", headers={"referer": "http://[bad/?a"})
    assert reply.status_code == 200 and "private" in reply.headers["Cache-Control"]


def test_missing_flare():
    assert client.get("/flares/99").status_code == 404
    for id in ("99999999999999999999", "-99999999999999999999"):
        assert client.get(f"/api/flares/{id}").status_code == 404


def test_health_fails_when_out_of_date():
    assert client.get("/health").status_code == 503
    with sessions() as session:
        session.add(UpdateRun(source="FLARES", last_attempt=PEAK, last_success=datetime.now()))
        session.commit()
    assert client.get("/health").status_code == 200


def test_backfill_problems_are_only_shown_locally():
    local = TestClient(app, client=("192.168.1.5", 50000))
    assert local.get("/health/backfill").status_code == 200  # never run
    with sessions() as session:
        session.add(UpdateRun(source="BACKFILL", last_attempt=PEAK, error="AIA: jsoc is down"))
        session.commit()
    reply = local.get("/health/backfill")
    assert reply.status_code == 503 and "jsoc is down" in reply.text
    # Through a proxy, even one that is not trusted to name the visitor, or straight from outside
    proxied = local.get("/health/backfill", headers={"X-Forwarded-For": "8.8.8.8"})
    outside = TestClient(app, client=("8.8.8.8", 50000)).get("/health/backfill")
    assert proxied.status_code == outside.status_code == 404
    assert "jsoc is down" not in client.get("/about").text + client.get("/api/instruments").text


def test_csv_holds_no_connection_while_sending(monkeypatch):
    monkeypatch.setattr(filters, "CSV_BATCH", 1)
    pool = sessions.kw["bind"].pool
    before, sent = pool.checkedout(), []
    for text in filters.csv_lines(sessions, filters.Search()):
        assert pool.checkedout() == before
        sent.append(text)
    assert "".join(sent) == client.get("/flares.csv").text and len(sent) == 3


def test_repeated_instruments_count_once():
    assert filters.Search(observed_by=["IRIS", "XRT", "IRIS"]).observed_by == ["IRIS", "XRT"]
    assert client.get("/?" + "observed_by=IRIS&" * 1500).text.count("observed_by=IRIS") < 100


def test_each_visitor_has_a_download_limit(monkeypatch):
    monkeypatch.setattr(app_module, "HOURLY_DOWNLOADS", 1)
    monkeypatch.setattr(app_module, "started", {})
    monkeypatch.setattr(light_curves, "save", lambda session, flare: "{}")
    codes = [client.get("/api/flares/2/lightcurve").status_code for _ in range(3)]
    assert codes == [200, 429, 429]  # and the refusals gave back their download slots
    monkeypatch.setattr(app_module, "HOURLY_DOWNLOADS_ALL", 2)  # refusals do not count
    other = TestClient(app, client=("other", 1))
    assert other.get("/api/flares/2/lightcurve").status_code == 200
    third = TestClient(app, client=("third", 1))
    assert third.get("/api/flares/2/lightcurve").status_code == 429


def test_robots_and_docs():
    assert "Disallow: /api/" in client.get("/robots.txt").text
    page = client.get("/docs").text
    assert "https://" not in page
    for address in re.findall(r'(?:src|href)="([^"]+)"', page):
        assert client.get(address).status_code == 200


def test_error_details_are_not_public():
    with sessions() as session:
        session.add(UpdateRun(source="EIS", last_attempt=PEAK, error="OSError: /secret/path"))
        session.commit()
    reply = client.get("/api/instruments")
    assert "secret" not in reply.text and "latest update failed" in reply.text


@pytest.mark.parametrize("path", ["/", "/flares/1", "/flares.csv", "/static/site.js", "/none"])
def test_security_headers(path):
    reply = client.get(path)
    assert reply.headers["X-Content-Type-Options"] == "nosniff"
    assert "script-src 'self';" in reply.headers["Content-Security-Policy"]
    assert "<script>" not in reply.text  # the policy would block it


def test_no_redirect_to_the_name_a_visitor_sent():
    reply = client.get("/about/", headers={"host": "evil.example"}, follow_redirects=False)
    assert reply.status_code == 404


def test_shared_minutes():
    """Instruments that both watched a flare but never at once, and overlapping periods."""
    P = PEAK
    rows = {
        # IRIS then RHESSI: both observed, never together
        101: [("IRIS", P - timedelta(minutes=12), P), ("RHESSI", P, P + timedelta(minutes=9))],
        # 2 + 2 minutes together, in two separate periods
        102: [
            ("IRIS", P - timedelta(minutes=12), P + timedelta(minutes=2)),
            ("RHESSI", P - timedelta(minutes=5), P - timedelta(minutes=3)),
            ("RHESSI", P, P + timedelta(minutes=4)),
        ],
        # XRT images at P and P+3 min, each counted from a minute before to a minute after
        103: [
            ("IRIS", P - timedelta(minutes=12), P + timedelta(minutes=9)),
            ("XRT", P, P + timedelta(milliseconds=1)),
            ("XRT", P + timedelta(minutes=3), P + timedelta(minutes=3, milliseconds=1)),
        ],
    }

    def ids(query):
        found = client.get(f"/api/flares?{query}").json()["flares"]
        return {f["id"] for f in found} & set(rows)

    with sessions() as session:
        for id, windows in rows.items():
            ends = P - timedelta(minutes=12), P, P + timedelta(minutes=9)
            session.add(Flare(**flare_row(id, *ends, "M1.0", 1e-5)))
            session.flush()
            for code in dict.fromkeys(code for code, _, _ in windows):
                session.add(Observation(flare_id=id, instrument=code, status="observed"))
            for code, start, end in windows:
                session.add(ObservationWindow(flare_id=id, instrument=code, start=start, end=end))
        session.commit()
    try:
        both = "observed_by=IRIS&observed_by=RHESSI"
        assert ids(both) == {101, 102}
        assert ids(f"{both}&shared_minutes=0") == {101, 102}
        assert ids(f"{both}&shared_minutes=4") == {102}
        assert ids(f"{both}&shared_minutes=4.5") == set()
        assert ids("observed_by=IRIS&observed_by=XRT&shared_minutes=4") == {103}
        assert ids("observed_by=IRIS&observed_by=XRT&shared_minutes=4.5") == set()
        # Both options together: a rise coverage that no flare here has leaves none
        assert ids(f"{both}&shared_minutes=4&min_rise_coverage=10") == set()
        assert ids(f"{both}&shared_minutes=4&min_rise_coverage=0") == {102}
        # One instrument: ignored, and the form says so
        assert ids("observed_by=IRIS&shared_minutes=100") == {101, 102, 103}
        assert "so it is ignored" in client.get("/?observed_by=IRIS&shared_minutes=100").text
        # Out-of-range and non-finite values are refused, not crashes
        for bad in ("inf", "1e300", "nan", "-1", "1441"):
            assert client.get(f"/api/flares?{both}&shared_minutes={bad}").status_code == 422
            assert client.get(f"/?{both}&shared_minutes={bad}").status_code == 422
        # Fractions are accepted, and the form takes them too
        assert ids(f"{both}&shared_minutes=4.5") == set()
        assert 'step="any"' in client.get("/").text
        # The note about unknown positions counts only flares that pass the shared time too
        page = client.get(f"/?{both}&shared_minutes=4&position=centre").text
        assert "1 more flare matches your other filters" in page
        # Count, pages and CSV agree
        api = client.get(f"/api/flares?{both}&shared_minutes=4&size=1&page=1").json()
        assert api["total"] == 1 and [f["id"] for f in api["flares"]] == [102]
        empty = client.get(f"/api/flares?{both}&shared_minutes=4&size=1&page=2").json()
        assert empty["flares"] == []
        lines = client.get(f"/flares.csv?{both}&shared_minutes=4").text.splitlines()
        assert [line.split(",")[0] for line in lines[1:]] == ["102"]
    finally:
        with sessions() as session:
            for id in rows:
                session.delete(session.get(Flare, id))
            session.commit()
