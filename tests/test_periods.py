from datetime import datetime, timedelta
from types import SimpleNamespace

from solar_flare_finder.core.matching import (
    MINUTE,
    all_at_once,
    by_instrument,
    flare_period,
    observing_time,
    shared_time,
)

START = datetime(2013, 11, 9, 6)


def at(minute):
    return START + timedelta(minutes=minute)


def periods(*windows):
    """Windows are (instrument, first minute, last minute) of a 10-minute flare."""
    windows = [SimpleNamespace(instrument=i, start=at(a), end=at(b)) for i, a, b in windows]
    return by_instrument(windows, START, at(10))


def test_only_the_flare_counts():
    found = periods(("EIS", -60, 6), ("EIS", 5, 8), ("AIA", 11, 12))
    assert found == {"EIS": [[at(0), at(8)]]}


def test_all_at_once():
    aia, eis = ("AIA", 0, 10), ("EIS", 0, 4)
    assert all_at_once(periods(aia, eis, ("EIS", 6, 9))) == [[at(0), at(4)], [at(6), at(9)]]
    assert all_at_once(periods(aia, eis, ("IRIS", 4, 10))) == []  # one after the other
    assert all_at_once(periods()) == []


def test_period_needs_an_end():
    assert flare_period(at(0), at(1), None) is None
    assert flare_period(at(1), at(1), at(1)) == (at(0), at(2))


def test_shared_time_adds_separate_periods():
    found = periods(("IRIS", 0, 10), ("RHESSI", 1, 3), ("RHESSI", 5, 7))
    assert shared_time(found) == timedelta(minutes=4)
    assert shared_time(periods(("IRIS", 0, 4), ("RHESSI", 4, 10))) == timedelta(0)  # touching only


def test_each_image_counts_a_minute_either_side_within_the_flare():
    image = [[at(3), at(3) + timedelta(milliseconds=1)]]
    assert observing_time(image, START, at(10), snapshots=True) == [
        [at(2), at(4) + timedelta(milliseconds=1)]
    ]
    assert observing_time([[at(0), at(0)]], START, at(10), snapshots=True) == [[at(0), at(1)]]
    assert observing_time([[at(3), at(4)]], START, at(10), snapshots=False) == [[at(3), at(4)]]
    assert MINUTE == timedelta(minutes=1)
