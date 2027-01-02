"""The real backfill, with only the network and the clock replaced."""

import io
import json
import urllib.error
from collections import Counter
from datetime import datetime, timedelta
from http.client import IncompleteRead
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from solar_flare_finder import cli
from solar_flare_finder.core import InstrumentSpec, Window
from solar_flare_finder.instruments import rhessi, sources
from solar_flare_finder.instruments.base import Instrument
from solar_flare_finder.pipeline import build_flare_list as flares
from solar_flare_finder.pipeline import update
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import Observation, UpdateRun

LMSAL = "www.lmsal.com"
MINUTE = timedelta(minutes=1)


class Daily(Instrument):
    """Needs one file from its server for each day, like most instruments."""

    def __init__(self, code, server):
        self.spec = InstrumentSpec(code, "Fake", datetime(1995, 1, 1), None)
        self.server = server

    def windows(self, start, end):
        reply = sources.fetch(f"https://{self.server}/{self.spec.code}/{start:%Y-%m-%d}")
        if reply == b"unreadable":
            raise ValueError("cannot read this")
        return [Window(start, end)]


class Internet:
    """Every request takes a second. Set replies[part of a URL] to an answer or an error."""

    def __init__(self):
        self.seconds = 1000.0
        self.requests = []  # (seconds, server, what was asked for)
        self.agents = set()
        self.replies = {}
        self.back_at = float("inf")  # when every problem is over

    def monotonic(self):
        return self.seconds

    def sleep(self, seconds):
        self.seconds += seconds

    def urlopen(self, request, timeout):
        url = urlsplit(request.full_url)
        month = parse_qs(url.query).get("event_starttime", [""])[0][:7]
        asked = f"positions {month}" if month else url.path[1:]
        self.requests.append((self.seconds, url.hostname, asked))
        self.agents.add(request.get_header("User-agent"))
        self.seconds += 1
        reply = b'{"result": []}' if month else b"fine"
        for part, answer in self.replies.items():
            if part in f"{url.hostname}/{asked}" and self.seconds < self.back_at:
                reply = answer
        if isinstance(reply, int):
            raise urllib.error.HTTPError(request.full_url, reply, "error", {}, None)
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)

    @property
    def asked(self):
        return [what for _, _, what in self.requests]

    def gaps(self, server):
        """The seconds from each reply to the next request to the same server."""
        times = [t for t, s, _ in self.requests if s == server]
        return [b - a - 1 for a, b in zip(times, times[1:])]


@pytest.fixture
def internet(monkeypatch):
    fake = Internet()
    monkeypatch.setattr(sources.urllib.request, "urlopen", fake.urlopen)
    monkeypatch.setattr(sources, "time", fake)
    return fake


@pytest.fixture
def sessions(tmp_path):
    return open_database(tmp_path / "test.db")


def use(monkeypatch, **servers):
    """Replace every instrument, such as AIA="jsoc"."""
    fakes = {code: Daily(code, server) for code, server in servers.items()}
    monkeypatch.setattr(update, "INSTRUMENTS", fakes)


def save(sessions, *dates):
    """A flare at noon on each date."""
    rows = []
    for date in dates:
        peak = datetime.fromisoformat(f"{date}T12:00")
        id = f"{peak:%Y%m%d%H%M}"
        rows.append(
            flares.flare_row(id, peak - 10 * MINUTE, peak, peak + 10 * MINUTE, "C1.0", 1e-6)
        )
    with sessions() as session:
        flares.save_flares(session, rows, datetime(1995, 1, 1), datetime(2030, 1, 1))


def backfill(sessions, codes=None, start=datetime(1995, 1, 1), end=datetime(2020, 1, 1)):
    update.backfill(sessions, start, end, codes)


def results(sessions):
    """The number of stored results for each instrument."""
    with sessions() as session:
        return Counter(session.scalars(select(Observation.instrument)))


def error(sessions, source):
    with sessions() as session:
        run = session.get(UpdateRun, source)
        return run and run.error


def test_newest_month_first_with_positions_before_every_instrument(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc", ESP="lasp")
    save(sessions, "2013-11-05", "2013-11-06", "2014-02-01")
    backfill(sessions)
    assert internet.asked == [
        "positions 2014-02",
        "AIA/2014-02-01",
        "ESP/2014-02-01",
        "positions 2013-11",
        "AIA/2013-11-05",
        "AIA/2013-11-06",
        "ESP/2013-11-05",
        "ESP/2013-11-06",
    ]
    assert results(sessions) == {"AIA": 3, "ESP": 3}


def test_finished_months_need_no_requests(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc", ESP="lasp")
    save(sessions, "2013-11-05", "2014-02-01")
    backfill(sessions, start=datetime(2014, 1, 1))
    backfill(sessions, ["AIA"])
    internet.requests.clear()
    backfill(sessions)
    assert internet.asked == ["positions 2013-11", "ESP/2013-11-05"]
    internet.requests.clear()
    backfill(sessions)
    assert internet.asked == []


def test_one_instrument_uses_the_stored_positions(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc", ESP="lasp")
    save(sessions, "2014-02-01")
    backfill(sessions, ["ESP"])
    assert internet.asked == ["ESP/2014-02-01"]


def test_a_new_position_is_used_and_fills_the_flare_in_again(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc", ESP="lasp")
    save(sessions, "2014-02-01", "2014-02-20")
    backfill(sessions, ["AIA"])
    found = [
        {"event_peaktime": f"2014-02-{day}T12:01:00", "hpc_x": 100, "hpc_y": 50}
        for day in ("01", "20")
    ]
    internet.replies["positions"] = json.dumps({"result": found}).encode()
    # Flares outside the dates keep their position, because their results would not be replaced.
    backfill(sessions, start=datetime(2014, 2, 10))
    assert results(sessions) == {"AIA": 2, "ESP": 1}
    with sessions() as session:
        sources_ = session.scalars(select(flares.Flare.position_source).order_by(flares.Flare.id))
        assert sources_.all() == [None, "HEK"]


def test_waits_after_each_reply_and_longest_for_lmsal(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc", HMI="jsoc", ESP="lasp", EIS=LMSAL)
    save(sessions, "2014-01-05", "2014-01-06", "2014-02-01")
    started = internet.seconds
    backfill(sessions)
    assert min(internet.gaps("jsoc")) == 10  # also between two instruments
    assert min(internet.gaps("lasp")) >= 10
    assert min(internet.gaps(LMSAL)) == 60  # also between positions and an instrument
    # It may have been restarted just after a request.
    assert internet.requests[0][:2] == (started + 60, LMSAL)


def test_other_work_counts_towards_the_wait(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc", ESP="lasp")
    save(sessions, "2014-01-05", "2014-02-01")
    backfill(sessions, ["AIA", "ESP"])
    # jsoc, lasp, then jsoc after ten seconds in total, not twenty
    assert internet.gaps("jsoc") == [10]


HOUR = 3600


def test_a_server_that_is_down_is_tried_again_every_hour(internet, sessions, monkeypatch):
    use(monkeypatch, EIS=LMSAL)
    save(sessions, "2014-02-01")
    internet.replies["EIS"] = 500
    backfill(sessions, ["EIS"])
    # Three quick attempts, as slow as any other request, then three an hour apart.
    assert internet.gaps(LMSAL) == [60, 60, HOUR, HOUR, HOUR]
    assert results(sessions) == {}


def test_carries_on_when_the_server_is_back(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc")
    save(sessions, "2014-02-01", "2014-02-02")
    internet.replies["jsoc"] = TimeoutError("timed out")
    internet.back_at = internet.seconds + 1.5 * HOUR
    backfill(sessions)
    assert results(sessions) == {"AIA": 2}
    assert not error(sessions, "BACKFILL")


def test_only_a_backfill_is_slow_and_every_request_names_the_project(
    internet, sessions, monkeypatch
):
    use(monkeypatch, AIA="jsoc")
    save(sessions, "2014-02-01", "2014-02-02")
    backfill(sessions)
    with_backfill = len(internet.requests)
    update.update_instrument(
        sessions,
        update.INSTRUMENTS["AIA"],
        datetime(2014, 1, 1),
        datetime(2014, 3, 1),
        refresh=True,
    )
    (_, _, first), (_, _, second) = internet.requests[with_backfill:]
    assert (first, second) == ("AIA/2014-02-01", "AIA/2014-02-02")
    assert internet.gaps("jsoc")[-1] == 0
    (agent,) = internet.agents
    assert "github.com/james-kc/solar_flare_finder" in agent


def test_loading_every_position_is_slow_too(internet, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "build_flare_list", lambda session: 2)
    monkeypatch.setenv("SFF_DATABASE", str(tmp_path / "test.db"))
    save(open_database(), "2013-11-05", "2014-02-01")
    sample = Path(__file__).parent / "samples/hessi_flare_list.txt"
    internet.replies["hessi_flare_list"] = sample.read_bytes()
    monkeypatch.setattr("sys.argv", ["solar-flare-finder", "flares"])
    rhessi._flare_list.cache_clear()
    cli.main()
    rhessi._flare_list.cache_clear()
    assert internet.asked[0].endswith("hessi_flare_list.txt")
    assert internet.asked[1:] == ["positions 2013-11", "positions 2014-02"]
    assert internet.gaps(LMSAL) == [60]


@pytest.mark.parametrize("code", [403, 429])
def test_a_refusal_stops_that_server_only(internet, sessions, monkeypatch, code):
    use(monkeypatch, AIA="jsoc", HMI="jsoc", ESP="lasp")
    save(sessions, "2013-11-05", "2014-02-01", "2014-02-02")
    internet.replies["AIA/2014-02-01"] = code
    backfill(sessions)
    assert [a for a in internet.asked if "positions" not in a] == [
        "AIA/2014-02-01",
        "ESP/2014-02-01",
        "ESP/2014-02-02",
        "ESP/2013-11-05",
    ]
    assert results(sessions) == {"ESP": 3}  # the others stay "not checked yet"
    assert str(code) in error(sessions, "AIA") and str(code) in error(sessions, "HMI")
    assert str(code) in error(sessions, "BACKFILL")


@pytest.mark.parametrize("problem", [503, TimeoutError("timed out"), IncompleteRead(b"")])
def test_a_server_that_stays_down_is_stopped(internet, sessions, monkeypatch, problem):
    use(monkeypatch, AIA="jsoc", HMI="jsoc", ESP="lasp")
    save(sessions, "2013-11-05", "2014-02-01", "2014-02-02")
    internet.replies["jsoc"] = problem
    backfill(sessions)
    # Another day shows that it is not just one bad file, without waiting for hours again.
    jsoc = [what for _, server, what in internet.requests if server == "jsoc"]
    assert jsoc == ["AIA/2014-02-01"] * 6 + ["AIA/2014-02-02"] * 3
    assert internet.gaps("jsoc").count(HOUR) == 3
    assert results(sessions) == {"ESP": 3}
    assert "AIA, HMI: jsoc" in error(sessions, "BACKFILL")


def test_one_bad_file_does_not_stop_a_server(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc")
    save(sessions, "2014-01-01", "2014-02-01", "2014-02-02", "2014-02-03")
    internet.replies["2014-02-01"] = internet.replies["2014-02-03"] = 500
    backfill(sessions)
    assert results(sessions) == {"AIA": 2}
    assert "AIA" in error(sessions, "BACKFILL")  # because there are gaps
    internet.replies.clear()
    backfill(sessions)
    assert results(sessions) == {"AIA": 4}
    assert not error(sessions, "BACKFILL")


def test_unreadable_replies_stop_one_instrument(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc", HMI="jsoc")
    save(sessions, "2013-10-01", "2013-11-05", "2014-02-01", "2014-02-02")
    internet.replies["AIA"] = b"unreadable"
    backfill(sessions)
    assert [a for a in internet.asked if "AIA" in a] == [
        "AIA/2014-02-01",
        "AIA/2014-02-02",
        "AIA/2013-11-05",
    ]
    assert results(sessions) == {"HMI": 4}
    assert "cannot read this" in error(sessions, "AIA")


def test_a_missing_file_is_not_a_failure(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc")
    save(sessions, "2014-02-01", "2014-02-02", "2014-02-03", "2014-02-04")
    internet.replies["AIA"] = 404
    backfill(sessions)
    assert results(sessions) == {"AIA": 4}
    with sessions() as session:
        assert set(session.scalars(select(Observation.status))) == {"unknown"}


@pytest.mark.parametrize("problem", [403, 500, b"unreadable"])
def test_ends_when_positions_cannot_be_loaded(internet, sessions, monkeypatch, problem):
    use(monkeypatch, AIA="jsoc")
    save(sessions, "2013-10-01", "2013-11-05", "2014-02-01")
    internet.replies["positions 2013-11"] = problem
    backfill(sessions)
    assert internet.asked[:2] == ["positions 2014-02", "AIA/2014-02-01"]
    assert set(internet.asked[2:]) == {"positions 2013-11"}
    assert results(sessions) == {"AIA": 1}
    assert error(sessions, "POSITIONS") and "POSITIONS" in error(sessions, "BACKFILL")


def test_ends_after_the_month_in_which_lmsal_refuses(internet, sessions, monkeypatch):
    use(monkeypatch, EIS=LMSAL, IRIS=LMSAL, ESP="lasp")
    save(sessions, "2013-11-05", "2014-02-01")
    internet.replies["EIS"] = 429
    backfill(sessions)
    assert internet.asked == ["positions 2014-02", "EIS/2014-02-01", "ESP/2014-02-01"]


def test_stops_asking_for_positions_when_no_instrument_is_left(internet, sessions, monkeypatch):
    use(monkeypatch, AIA="jsoc")
    save(sessions, "2013-11-05", "2014-02-01")
    internet.replies["AIA"] = 403
    backfill(sessions)
    assert internet.asked == ["positions 2014-02", "AIA/2014-02-01"]
