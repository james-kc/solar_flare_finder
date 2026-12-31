"""The parts that need JavaScript, in the real Chrome."""

import json
import socket
import threading
import time
from datetime import datetime, timedelta

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from solar_flare_finder.pipeline.build_flare_list import flare_row
from solar_flare_finder.pipeline.light_curves import time_range
from solar_flare_finder.storage.models import (
    Flare,
    LightCurve,
    Observation,
    ObservationWindow,
    Ranking,
)
from solar_flare_finder.web.app import app, sessions

PEAK = datetime(2013, 11, 9, 6, 32)
ID = 50


@pytest.fixture(scope="module")
def site():
    """The address of a running site with one flare, whose light curves are already saved."""
    times = PEAK - timedelta(minutes=12), PEAK, PEAK + timedelta(minutes=9)
    with sessions() as session:
        flare = Flare(**flare_row(ID, *times, "C3.4", 3.4e-6))
        session.add(flare)
        session.flush()
        start, end = time_range(flare)
        curve = {"name": "GOES", "unit": "W/m²", "problem": None}
        curve |= {"seconds": [0, 600, 1200], "values": [1e-6, 3e-6, 2e-6]}
        data = {"flare_id": ID, "start": start.isoformat(), "end": end.isoformat()}
        session.add(LightCurve(flare_id=ID, data=json.dumps(data | {"series": [curve]})))
        session.add(Observation(flare_id=ID, instrument="IRIS", status="observed", frac_obs=0.4))
        session.add(ObservationWindow(flare_id=ID, instrument="IRIS", start=PEAK, end=times[2]))
        session.add(Ranking(flare_id=ID, together=0, share=0))
        session.commit()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        while not server.started and thread.is_alive():
            time.sleep(0.05)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        server.should_exit = True
        thread.join()
    with sessions() as session:
        session.delete(session.get(Flare, ID))
        session.commit()


@pytest.fixture
def page(site):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(base_url=site)
        problems = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.on("console", lambda m: m.type == "error" and problems.append(m.text))
        yield page
        browser.close()
    assert problems == []  # such as a script that the security policy blocked


def test_graph_draws_and_zooms_with_the_rows(page):
    page.goto(f"/flares/{ID}")
    curve = page.locator("#light-curves svg:not(.loading) path")  # not the loading animation
    expect(curve).to_have_count(1)
    bar = page.locator(".track i:not(.whole)")
    before, width = curve.get_attribute("d"), bar.bounding_box()["width"]

    graph = page.locator("#light-curves svg")
    graph.scroll_into_view_if_needed()
    box = graph.bounding_box()
    middle = box["y"] + box["height"] / 2
    page.mouse.move(box["x"] + box["width"] * 0.4, middle)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] * 0.8, middle, steps=4)
    page.mouse.up()
    reset = page.get_by_role("button", name="Reset zoom")
    expect(reset).to_be_visible()
    assert curve.get_attribute("d") != before and bar.bounding_box()["width"] > 1.5 * width

    reset.click()
    assert curve.get_attribute("d") == before


def test_search_follows_a_change_and_theme_is_kept(page):
    page.goto("/")
    page.get_by_role("button", name="Colours").click()
    page.locator('.chip:has([value="IRIS"])').click()
    page.wait_for_url("**observed_by=IRIS**")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")


def test_filters_stay_in_place_when_the_results_change(page):
    page.set_viewport_size({"width": 1440, "height": 600})
    page.goto("/")
    page.evaluate("scrollTo(0, 300)")
    chip = page.locator('.chip:has([value="IRIS"])')
    before = chip.bounding_box()["y"]
    chip.locator("input").evaluate("e => e.click()")  # page.click could scroll by itself
    page.wait_for_url("**observed_by=IRIS**")
    expect(chip.locator("input")).to_be_focused()
    assert page.evaluate("scrollY") == 300 and chip.bounding_box()["y"] == before


@pytest.mark.parametrize(
    "address", ["/", "/?open=SDO", "/?open=SDO&open=Hinode", "/best", "/best?detailed=1"]
)
def test_no_instrument_is_cut_off(page, address):
    page.goto(address)
    # Either side of the widths where the layout changes in style.css, and a phone.
    for width in (1440, 1190, 1180, 870, 860, 390):
        page.set_viewport_size({"width": width, "height": 900})
        hidden = page.locator(".sheet").evaluate("e => e.scrollWidth - e.clientWidth")
        assert hidden == 0, f"{hidden} px cut off at {width} px"


def test_missions_open_without_javascript(site):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(base_url=site, java_script_enabled=False)
        page.set_default_timeout(5000)
        page.goto("/")
        aia = page.locator("tbody td", has_text="AIA").first
        expect(aia).to_be_hidden()
        page.get_by_role("link", name="SDO (show its instruments)").click()
        page.get_by_role("link", name="Hinode (show its instruments)").click()
        for name in ("AIA", "XRT"):
            expect(page.get_by_role("columnheader", name=name)).to_be_visible()
        page.get_by_role("link", name="SDO (hide its instruments)").click()
        expect(page.get_by_role("columnheader", name="AIA")).to_have_count(0)
        expect(page.get_by_role("columnheader", name="XRT")).to_be_visible()
        # A phone still lists every instrument, and not the count.
        page.set_viewport_size({"width": 390, "height": 900})
        expect(page.locator("tbody .folded .short", has_text="AIA")).to_be_visible()
        expect(page.locator("td.closed")).to_be_hidden()
        browser.close()


def test_image_times_fit_a_phone_without_javascript(site):
    with sessions() as session:  # far more separate periods than any flare has so far
        times = [PEAK + timedelta(minutes=3 * n) for n in range(-200, 200)]
        added = [
            ObservationWindow(flare_id=ID, instrument="XRT", start=t, end=t + timedelta(minutes=1))
            for t in times
        ]
        session.add_all(added)
        session.commit()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="chrome")
                page = browser.new_page(base_url=site, java_script_enabled=False)
                page.set_viewport_size({"width": 390, "height": 900})
                page.goto(f"/flares/{ID}")
                expect(page.get_by_text("(covers the peak)")).to_be_visible()
                box = page.locator(".images").evaluate("e => [e.scrollWidth, e.clientWidth]")
                assert box[0] == box[1]
                assert page.evaluate("document.documentElement.scrollWidth") == 390
                browser.close()
        finally:
            for window in added:
                session.delete(window)
            session.commit()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_phone_cards_group_instruments_by_mission(page, scheme):
    page.emulate_media(color_scheme=scheme)
    page.set_viewport_size({"width": 390, "height": 900})
    page.goto("/?start=2013-11-09&end=2013-11-09")
    card = page.locator("tbody tr", has=page.locator(f'a[href="/flares/{ID}"]'))
    names = card.locator(".mission")
    expect(names).to_have_text(["RHESSI", "Fermi", "SDO", "Hinode", "IRIS", "SOHO"])
    # What is beside each name, from left to right.
    rows = card.evaluate("""card => {
      const cells = [...card.querySelectorAll("td:not(.class)")].filter(e => e.offsetWidth);
      return cells.filter(e => e.matches(".mission")).map(name => {
        const bottom = Math.round(name.getBoundingClientRect().bottom);
        return cells
          .filter(e => e !== name && Math.abs(e.getBoundingClientRect().bottom - bottom) < 3)
          .map(e => e.querySelector(".short")?.textContent ?? "");
      });
    }""")
    sdo, hinode = ["AIA", "HMI", "MEGSA", "MEGSB", "ESP"], ["EIS", "XRT", "SOT"]
    assert rows == [[""], [""], sdo, hinode, [""], ["EIT"]]
    assert page.evaluate("document.documentElement.scrollWidth") == 390
    page.set_viewport_size({"width": 1440, "height": 900})
    expect(names.first).to_be_hidden()


def test_sort_list_is_only_for_phones(page):
    page.goto("/?sort=-class")
    page.locator(".toggle").evaluate("e => e.click()")  # open the filters at every width
    for width, shown in ((1440, False), (870, False), (390, True)):
        page.set_viewport_size({"width": width, "height": 900})
        expect(page.locator(".sort-by")).to_be_visible(visible=shown)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.locator('.chip:has([value="IRIS"])').click()
    page.wait_for_url("**observed_by=IRIS**sort=-class**")  # hidden, but still keeps the order
