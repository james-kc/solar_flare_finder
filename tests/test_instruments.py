import io
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from solar_flare_finder.instruments import INSTRUMENTS, hinode, sources
from solar_flare_finder.instruments.base import NoData
from solar_flare_finder.instruments.fermi import parse_position_history
from solar_flare_finder.instruments.rhessi import parse_flare_list, parse_observing_summary
from solar_flare_finder.instruments.sdo_eve import parse_exposures


def as_bytes(*hdus):
    out = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(), *hdus]).writeto(out)
    return out.getvalue()


def test_registry_codes():
    assert all(code == i.spec.code for code, i in INSTRUMENTS.items())
    assert len(INSTRUMENTS) == 8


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


def test_hcr_refuses_the_wrong_instrument():
    with pytest.raises(RuntimeError):
        sources.parse_hcr([hcr_event(instrument="IRIS")], "EIS")


def test_hinode_catalogue():
    content = (Path(__file__).parent / "samples/xrt20061019_0000_NE1.geny").read_bytes()
    (window,) = sources.parse_hinode(content)
    assert window.start.date() == datetime(2006, 10, 19).date()
    assert window.end > window.start and window.xfov > 0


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


def test_missing_day_is_no_data(monkeypatch):
    monkeypatch.setattr(sources, "listing", lambda url: [])
    with pytest.raises(NoData):
        INSTRUMENTS["XRT"].windows(datetime(2009, 5, 1), datetime(2009, 5, 1, 1))
