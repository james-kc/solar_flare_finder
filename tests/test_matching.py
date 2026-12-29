from datetime import datetime, timedelta

import pytest

from solar_flare_finder.core import InstrumentSpec, SolarFlare, Window
from solar_flare_finder.core.matching import match

T = datetime(2013, 11, 9, 23, 50)  # the test flare crosses midnight
FULL_SUN = InstrumentSpec("A", "M", datetime(2010, 1, 1), datetime(2020, 1, 1), has_flare_flag=True)
POINTED = InstrumentSpec("B", "M", datetime(2010, 1, 1), None, needs_pointing=True)
CAMERA = InstrumentSpec("C", "M", datetime(2010, 1, 1), None, needs_pointing=True, snapshots=True)


def at(minutes):
    return T + timedelta(minutes=minutes)


def flare(**kw):
    return SolarFlare(
        **{"start": T, "peak": at(10), "end": at(30), "loc_x": 50, "loc_y": -200} | kw
    )


def aimed(a, b, x=50, y=-200):
    return Window(at(a), at(b), x, y, 100, 100)


def test_overlapping_windows_are_not_counted_twice():
    r = match(flare(), FULL_SUN, [Window(at(-5), at(20)), Window(at(5), at(40))])
    assert (r.status, r.frac_obs, r.frac_obs_rise, r.frac_obs_fall) == ("observed", 1, 1, 1)


def test_separate_windows_add_up():
    r = match(flare(), FULL_SUN, [Window(at(0), at(5)), Window(at(20), at(30))])
    assert r.frac_obs == pytest.approx(0.5)
    assert r.frac_obs_rise == pytest.approx(0.5)
    assert r.frac_obs_fall == pytest.approx(0.5)


def test_no_windows():
    r = match(flare(), FULL_SUN, [])
    assert (r.status, r.frac_obs, r.observed_rise) == ("not_observed", 0, False)


@pytest.mark.parametrize("times", [{"peak": T}, {"end": at(10)}])
def test_zero_length_phase(times):
    r = match(flare(**times), FULL_SUN, [Window(at(-60), at(60))])
    assert (r.frac_obs, r.frac_obs_rise, r.frac_obs_fall) == (1, 1, 1)


@pytest.mark.parametrize("times", [{"end": None}, {"peak": at(-1400)}])
def test_unusable_times_are_unknown(times):
    r = match(flare(**times), FULL_SUN, [Window(at(0), at(30))])
    assert (r.status, r.frac_obs) == ("unknown", None)


def test_pointing():
    assert match(flare(), POINTED, [aimed(0, 30)]).status == "observed"
    assert match(flare(), POINTED, [aimed(0, 30, x=500)]).status == "not_observed"


def test_missing_position_is_unknown_only_if_the_instrument_was_observing():
    lost = flare(loc_x=None, loc_y=None)
    assert match(lost, POINTED, [aimed(0, 30)]).status == "unknown"
    assert match(lost, POINTED, [aimed(60, 90)]).status == "not_observed"
    assert match(lost, FULL_SUN, [Window(at(0), at(30))]).status == "observed"


def test_full_sun_images_count_without_a_position():
    def full(minutes):
        return Window(at(minutes), at(minutes + 0.01), image=True)

    lost = flare(loc_x=None, loc_y=None)
    away = aimed(5, 6, x=500)
    assert match(flare(), CAMERA, [full(5), away]).images == 1
    r = match(lost, CAMERA, [full(5), full(20), away])
    assert (r.status, r.images, r.observed_rise, r.observed_fall) == ("observed", 2, True, True)
    assert match(lost, CAMERA, [full(-5), away]).status == "unknown"
    assert match(lost, CAMERA, [full(-5)]).status == "not_observed"


def test_snapshots_have_no_fraction():
    r = match(flare(), CAMERA, [Window(at(5), at(5.001), 50, -200, 100, 100)])
    assert (r.status, r.observed_rise, r.observed_fall, r.frac_obs) == (
        "observed",
        True,
        False,
        None,
    )


def test_images_of_the_flare_are_counted():
    def image(minutes, x=50):
        return Window(at(minutes), at(minutes + 0.01), x, -200, 100, 100, image=True)

    scan = aimed(0, 30)
    # Two images at the same time still count as two. One is too early and one points elsewhere.
    images = [image(-5), image(5), image(5), image(20), image(20, x=500)]
    assert match(flare(), CAMERA, images).images == 3
    assert match(flare(), CAMERA, [scan, *images]).images == 3
    only_scan = match(flare(), CAMERA, [scan])
    assert (only_scan.status, only_scan.images) == ("observed", None)
    assert match(flare(), CAMERA, []).images is None


def test_not_operational():
    late = {k: v.replace(year=2021) for k, v in vars(flare()).items() if k in ("start", "peak")}
    assert match(flare(**late), FULL_SUN, []).status == "not_operational"


def test_flare_flag():
    windows = [Window(at(0), at(5)), Window(at(5), at(9), flare_flag=True)]
    assert match(flare(), FULL_SUN, windows).flare_flag is True
    assert match(flare(), FULL_SUN, windows[:1]).flare_flag is False
