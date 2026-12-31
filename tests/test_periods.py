from datetime import datetime, timedelta
from types import SimpleNamespace

from solar_flare_finder.core.matching import all_at_once, by_instrument, flare_period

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
