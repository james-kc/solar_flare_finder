from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from solar_flare_finder.core.matching import by_instrument, flare_period, observing_together

START = datetime(2013, 11, 9, 6)


def at(minute):
    return START + timedelta(minutes=minute)


def together(*windows, length=10):
    """Windows are (instrument, first minute, last minute) of a flare that starts at 0."""
    windows = [SimpleNamespace(instrument=i, start=at(a), end=at(b)) for i, a, b in windows]
    period = START, at(length)
    number, share, spans = observing_together(by_instrument(windows, *period), *period)
    minutes = [
        ((a - START).total_seconds() / 60, (b - START).total_seconds() / 60) for a, b in spans
    ]
    return number, pytest.approx(share), minutes


def test_most_instruments_for_at_least_half_the_flare():
    assert together(("AIA", 0, 10), ("HMI", 0, 10), ("IRIS", 4, 9)) == (3, 0.5, [(4, 9)])
    assert together(("AIA", 0, 10), ("HMI", 0, 10), ("IRIS", 5, 9)) == (2, 1, [(0, 10)])


def test_one_after_the_other_is_not_together():
    assert together(("AIA", 0, 5), ("IRIS", 5, 10)) == (1, 1, [(0, 10)])


def test_different_instruments_can_make_up_the_number():
    windows = ("AIA", 0, 10), ("EIS", 0, 4), ("IRIS", 6, 10)
    assert together(*windows) == (2, 0.8, [(0, 4), (6, 10)])


def test_parts_of_eve_count_once():
    assert together(("MEGSA", 0, 6), ("ESP", 5, 10), ("MEGSB", 0, 10)) == (1, 1, [(0, 10)])


def test_only_the_flare_counts_and_single_images_last_no_time():
    assert together(("AIA", -60, 5), ("EIT", 2, 2)) == (1, 0.5, [(0, 5)])
    assert together() == together(("AIA", 0, 4)) == (0, 0, [])


def test_period_needs_an_end():
    assert flare_period(at(0), at(1), None) is None
    assert flare_period(at(1), at(1), at(1)) == (at(0), at(2))
