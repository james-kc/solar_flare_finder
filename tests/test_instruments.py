import gzip
import io
import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from solar_flare_finder.instruments import INSTRUMENTS, eit, hinode, sdo, sdo_eve, sources
from solar_flare_finder.instruments.base import NoData
from solar_flare_finder.instruments.fermi import parse_position_history
from solar_flare_finder.instruments.rhessi import (
    parse_flare_list,
    parse_flare_positions,
    parse_observing_summary,
)
from solar_flare_finder.instruments.sdo_eve import parse_exposures

SAMPLES = Path(__file__).parent / "samples"


def as_bytes(*hdus):
    out = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(), *hdus]).writeto(out)
    return out.getvalue()


def test_registry_codes():
    assert all(code == i.spec.code for code, i in INSTRUMENTS.items())
    assert len(INSTRUMENTS) == 13


def hcr_event(**changes):
    return {
        "instrument": "EIS",
        "startTime": "2013-11-09 06:18:13",
        "stopTime": "2013-11-09 07:06:17",
        "xCen": 61.3,
        "yCen": -253.6,
        "xFov": 179.7,
        "yFov": 152,
    } | changes


def test_hcr():
    bad = [
        hcr_event(stopTime="2013-11-09 02:39:08"),  # ends before it starts
        hcr_event(stopTime="2014-03-09 02:39:08"),  # lasts for months
        hcr_event(xCen=None),
    ]
    (window,) = sources.parse_hcr([hcr_event(), *bad], "EIS")
    assert window.start == datetime(2013, 11, 9, 6, 18, 13)
    assert window.contains(50, -227) and not window.contains(200, -227)
    assert not window.image  # it lists scans, which are not counted


def test_hcr_is_not_utf8(monkeypatch):
    reply = json.dumps({"Events": [hcr_event(text="1330 Å")]}, ensure_ascii=False)
    monkeypatch.setattr(sources, "fetch", lambda url: reply.encode("latin-1"))
    assert len(sources.hcr_windows("EIS", datetime(2014, 2, 1), datetime(2014, 2, 2))) == 1


def test_hcr_refuses_the_wrong_instrument():
    with pytest.raises(RuntimeError):
        sources.parse_hcr([hcr_event(instrument="IRIS")], "EIS")


def test_hinode_catalogue():
    content = (SAMPLES / "xrt20061019_0000_NE1.geny").read_bytes()
    (window,) = sources.parse_hinode(content)
    assert window.start.date() == datetime(2006, 10, 19).date()
    assert window.end > window.start and window.xfov > 0
    assert window.image


def test_hinode_ignores_rows_without_a_field_of_view(monkeypatch):
    row = np.array(
        [(b"2013-11-09T00:00:00.000", 1.6, 60, -268, 0, 162)],
        [("DATE_OBS", "S23")] + [(k, "f8") for k in ("EXPTIME", "XCEN", "YCEN", "FOVX", "FOVY")],
    )
    monkeypatch.setattr(sources, "readsav", lambda name: {"p0": row})
    assert sources.parse_hinode(b"") == []


@pytest.mark.parametrize("year, filtergrams", [(2013, 1), (2020, 0)])
def test_sot_combines_scans_and_filtergrams(monkeypatch, year, filtergrams):
    monkeypatch.setattr(hinode, "hcr_windows", lambda name, start, end: [name])
    monkeypatch.setattr(hinode, "hinode_windows", lambda name, start, end: [name])
    day = datetime(year, 11, 9)
    assert INSTRUMENTS["SOT"].windows(day, day) == ["SOTSP"] + ["sot"] * filtergrams


def test_megsb_hours_are_inclusive():
    days = parse_exposures("date,doy,hours\n2013-11-09,313,6-7 20\n2013-11-10,314,-1\n")
    day = datetime(2013, 11, 9)
    assert [(w.start - day, w.end - day) for w in days[day]] == [
        (timedelta(hours=6), timedelta(hours=8)),
        (timedelta(hours=20), timedelta(hours=21)),
    ]
    assert days[datetime(2013, 11, 10)] == []


def test_fermi_needs_the_sun_and_no_saa():
    seconds = 405647943.0 + np.arange(6)
    table = fits.BinTableHDU.from_columns(
        [
            fits.Column("SCLK_UTC", "D", array=seconds),
            fits.Column("FLAGS", "I", array=[0, 1, 1, 3, 2, 1]),
        ],
        name="GLAST POS HIST",
    )
    table.header["MJDREFI"], table.header["MJDREFF"] = 51910, 7.428703703703703e-4
    windows = parse_position_history(as_bytes(table))
    assert [(w.end - w.start).total_seconds() for w in windows] == [2, 1]
    # 3 leap seconds had been added since the 2001 epoch by 2013.
    epoch = datetime(2001, 1, 1) + timedelta(seconds=405647943 - 3)
    assert abs(windows[0].start - epoch - timedelta(seconds=1)) < timedelta(seconds=0.01)


def test_rhessi_observing_summary():
    flags = np.array([[0, 0], [0, 0], [1, 0], [0, 1], [0, 0]], dtype="uint8")
    counts = np.array([[5, 5], [5, 5], [5, 5], [5, 5], [0, 0]], dtype="uint8")
    info = fits.BinTableHDU.from_columns(
        [
            fits.Column("UT_REF", "D", array=[1099958400.0]),
            fits.Column("TIME_INTV", "E", array=[4.0]),
            fits.Column("FLAG_IDS", "24A", dim="(12,2)", array=[["SAA_FLAG", "ECLIPSE_FLAG"]]),
        ],
        name="HSI_OBSSUMMFLAGINFO",
    )
    data = fits.BinTableHDU.from_columns(
        [fits.Column("FLAGS", "2B", array=flags)], name="HSI_OBSSUMMFLAGDATA"
    )
    rate = fits.BinTableHDU.from_columns(
        [fits.Column("COUNTRATE", "2B", array=counts)], name="HSI_OBSSUMMRATEDATA"
    )
    (window,) = parse_observing_summary(as_bytes(info, data, rate))
    assert window.start == datetime(2013, 11, 9)
    assert window.end == datetime(2013, 11, 9, 0, 0, 8)


def test_rhessi_flare_list():
    text = """HESSI Flare List
 13110845  9-Nov-2013 23:50:32 23:55:34 00:10:08  1176   2677   9885438 12-25 -936 -279 977 1893 A0
 13110902  9-Nov-2013 01:25:00 01:28:54 01:33:40 32042345142-214748364 67789 6-12 -30 -276 278 0 A0
"""
    assert parse_flare_list(text) == [
        (datetime(2013, 11, 9, 23, 50, 32), datetime(2013, 11, 10, 0, 10, 8)),
        (datetime(2013, 11, 9, 1, 25), datetime(2013, 11, 9, 1, 33, 40)),
    ]


def test_rhessi_flare_positions():
    """Real rows. One is marked valid at (0, 0), and one has a position that is not valid."""
    text = (SAMPLES / "hessi_flare_list.txt").read_text("latin-1")
    assert parse_flare_positions(text) == [
        (datetime(2002, 2, 28, 0, 4, 10), 924, -314),  # started the day before
        (datetime(2002, 4, 21, 1, 32, 2), 959, -235),  # two columns run together
        (datetime(2013, 11, 9, 0, 11, 34), -936, -279),
        (datetime(2013, 11, 9, 6, 31, 22), 71, -227),
        (datetime(2013, 11, 9, 6, 38, 6), 85, -234),
    ]


EIT_LISTS = ["eitlz_19960101_0010_NE234.geny", "eitlz_19960201_0054_NE553.geny"]


@pytest.fixture
def eit_archive(monkeypatch):
    """NASA's server with real records. Returns the names of the files that were read."""
    read = []

    def fetch(url):
        read.append(url.rsplit("/", 1)[-1])
        samples = {
            "lz_catalog.cat": "eit_lz_catalog.cat",
            "nominal_roll_attitude.dat": "soho_roll.dat",
        }
        return (SAMPLES / samples.get(read[-1], EIT_LISTS[0])).read_bytes()

    monkeypatch.setattr(eit, "listing", lambda url: EIT_LISTS)
    monkeypatch.setattr(eit, "fetch", fetch)
    caches = (eit._list, eit._catalogue, eit._corners, eit._rolls)
    for cache in caches:
        cache.cache_clear()
    yield read
    for cache in caches:
        cache.cache_clear()


def test_eit_leaves_out_dark_images(eit_archive):
    windows = INSTRUMENTS["EIT"].windows(datetime(1996, 1, 10), datetime(1996, 1, 10, 1))
    # The list has 132 full images, 85 partial and 17 dark.
    assert (len(windows), sum(w.full_sun for w in windows)) == (217, 132)
    assert all(w.image and w.end > w.start for w in windows)
    assert min(w.start for w in windows) == datetime(1996, 1, 2, 19, 12, 7, 185000)


def test_eit_partial_images_have_a_position(eit_archive):
    windows = INSTRUMENTS["EIT"].windows(datetime(1996, 1, 24, 9), datetime(1996, 1, 24, 10))
    (south,) = [w for w in windows if w.start == datetime(1996, 1, 24, 9, 16, 59, 458000)]
    # The planners called this one "Series 304/S Pole".
    assert south.contains(0, -900) and not south.contains(0, 900) and not south.contains(0, 0)


@pytest.mark.parametrize(
    ("time", "name", "flare"),
    [
        (datetime(2005, 5, 11, 19, 14, 20), b"efz20050511.170105", (686, -132)),
        (datetime(2006, 1, 25, 14, 9, 46), b"efz20060125.140125", (712, -243)),  # upside down
    ],
)
def test_eit_images_are_turned_with_soho(eit_archive, monkeypatch, time, name, flare):
    """Two images that were aimed at the region of a flare, listed twice as in the archive."""
    since = time - datetime(1858, 11, 17)
    row = (since.days, since.seconds * 1000, name, b"partial FOV")
    names = [("MJD", "i4"), ("TIME", "i4"), ("FILENAME", "S18"), ("OBJECT", "S20")]
    rows = np.array([row, row], names)
    monkeypatch.setattr(sources, "readsav", lambda name: {"p0": rows})
    (window,) = INSTRUMENTS["EIT"].windows(time, time)
    assert window.start == time
    assert window.contains(*flare) and not window.contains(-flare[0], -flare[1])


@pytest.mark.parametrize(
    ("start", "end", "lists"),
    [
        (datetime(1996, 1, 10), datetime(1996, 1, 10, 1), EIT_LISTS[:1]),
        (datetime(1996, 1, 31, 23, 50), datetime(1996, 2, 1, 0, 58), EIT_LISTS),
        (datetime(1996, 2, 10), datetime(1996, 2, 10, 1), EIT_LISTS[1:]),
    ],
)
def test_eit_reads_every_list_it_needs(eit_archive, start, end, lists):
    INSTRUMENTS["EIT"].windows(start, end)
    assert [n for n in eit_archive if n.startswith("eitlz")] == lists


def test_eit_continues_from_the_catalogue(eit_archive):
    start = datetime(2006, 7, 19)
    windows = INSTRUMENTS["EIT"].windows(start, datetime(2006, 7, 19, 1))
    # Not the dark image, nor the last image in the lists, which is 47 seconds later here.
    assert [(w.start, w.full_sun) for w in windows if w.start > datetime(2006, 7, 18, 23, 47)] == [
        (datetime(2006, 7, 19, 0, 0, 10), True),
        (datetime(2006, 7, 19, 11, 0, 14), False),
    ]
    assert all(w.image and w.end > w.start for w in windows)
    assert not any(n.startswith("eitlz") for n in eit_archive)


def test_eit_uses_both_sources_where_they_meet(eit_archive):
    windows = INSTRUMENTS["EIT"].windows(
        datetime(2006, 7, 18, 23, 40), datetime(2006, 7, 19, 0, 10)
    )
    assert datetime(2006, 7, 19, 0, 0, 10) in [w.start for w in windows]
    assert EIT_LISTS[1] in eit_archive


def test_eit_catalogue_images_are_turned_with_soho(eit_archive):
    time = datetime(2010, 1, 7, 19, 4, 35)
    (window,) = INSTRUMENTS["EIT"].windows(time, time)
    # NOAA had active region 11040 at N28E59 five hours later, and no other region.
    assert window.contains(-760, 480) and not window.contains(760, -480)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (datetime(2008, 3, 1), datetime(2008, 3, 1, 1)),  # a month with no images in the sample
        (datetime(2026, 11, 30, 13), datetime(2026, 11, 30, 14)),  # after the last image
        (datetime(2026, 12, 5), datetime(2026, 12, 5, 1)),
    ],
)
def test_eit_is_unknown_where_the_catalogue_has_nothing(eit_archive, start, end):
    with pytest.raises(NoData):
        INSTRUMENTS["EIT"].windows(start, end)


def test_missing_day_is_no_data(monkeypatch):
    monkeypatch.setattr(sources, "listing", lambda url: [])
    with pytest.raises(NoData):
        INSTRUMENTS["XRT"].windows(datetime(2009, 5, 1), datetime(2009, 5, 1, 1))


def jsoc_reply(times, quality):
    return {
        "status": 0,
        "count": len(times),
        "keywords": [
            {"name": "T_REC", "values": times},
            {"name": "QUALITY", "values": quality},
        ],
    }


def test_aia_leaves_out_eclipses_and_calibrations(monkeypatch):
    # Real values from the eclipse of 2014-03-10. 0x00200000 is still a good image.
    quality = ["0x00000000", "0x00200000", "0x00227000", "0x00000000", "0x00010000", "0x00040000"]
    times = [f"2014-03-10T06:{m:02}:01Z" for m in range(6)]
    monkeypatch.setattr(sdo, "_query", lambda *_: jsoc_reply(times, quality))
    day = datetime(2014, 3, 10, 6)
    windows = INSTRUMENTS["AIA"].windows(day, day + timedelta(minutes=6))
    assert [((w.start - day).seconds, (w.end - day).seconds) for w in windows] == [
        (1, 121),
        (181, 241),
    ]


def test_hmi_times_are_converted_from_tai(monkeypatch):
    times = [f"2014.03.10_06:{t}_TAI" for t in ("27:00", "27:45", "28:30")]
    reply = jsoc_reply(times, ["0x00014c00", "0x00014c20", "0xc0004820"])
    monkeypatch.setattr(sdo, "_query", lambda *_: reply)
    (window,) = INSTRUMENTS["HMI"].windows(datetime(2014, 3, 10, 6), datetime(2014, 3, 10, 7))
    assert window.start == datetime(2014, 3, 10, 6, 26, 25)  # 35 seconds behind TAI
    assert window.end == datetime(2014, 3, 10, 6, 27, 55)


def test_jsoc_gap_is_only_real_when_old(monkeypatch):
    monkeypatch.setattr(sdo, "_query", lambda *_: {"status": 0, "count": 0})
    old, recent = datetime(2016, 8, 3), sources.now() - timedelta(days=1)
    assert INSTRUMENTS["AIA"].windows(old, old + timedelta(hours=1)) == []
    with pytest.raises(NoData):
        INSTRUMENTS["AIA"].windows(recent, recent + timedelta(hours=1))


def test_jsoc_error_is_not_an_empty_result():
    with pytest.raises(RuntimeError):
        sdo.parse_jsoc({"status": 5, "error": "not a valid series"}, "", "utc")


def test_esp_leaves_out_flagged_and_missing_samples():
    columns = [
        fits.Column("SOD", "D", array=np.arange(6) * 0.25),
        fits.Column("L1C_FLAGS", "B", array=[0, 0, 8, 0, 0, 0]),
        fits.Column("QD", "D", array=[1e-3, 1e-3, 1e-3, 1e-3, -1, 1e-3]),
    ]
    content = gzip.compress(as_bytes(fits.BinTableHDU.from_columns(columns)))
    day = datetime(2014, 3, 10)
    windows = sdo_eve.parse_esp(content, day)
    assert [(w.end - w.start).total_seconds() for w in windows] == [0.5, 0.25, 0.25]
    assert windows[0].start == day


def test_esp_waits_until_the_file_is_final():
    day = sources.now() - timedelta(days=2)
    with pytest.raises(NoData):
        INSTRUMENTS["ESP"].windows(day, day)
