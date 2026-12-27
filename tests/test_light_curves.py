import gzip
import io
from datetime import datetime, timedelta

import h5py
import numpy as np
import pytest
from astropy.io import fits

from solar_flare_finder.instruments.base import NoData
from solar_flare_finder.pipeline import light_curves
from solar_flare_finder.pipeline.build_flare_list import flare_row
from solar_flare_finder.storage.models import Flare

DAY = datetime(2013, 11, 9)


def test_thin_averages_and_marks_gaps():
    seconds = np.array([0.0, 1, 2, 3, 20, 21])
    assert light_curves.thin(seconds, np.array([1.0, 3, 5, 7, 9, 11]), 2) == (
        [0.5, 2.5, 11.5, 20.5],
        [2, 6, None, 10],
    )


def test_thin_keeps_slow_samples():
    times, values = light_curves.thin(np.arange(5) * 60.0, np.arange(5.0), 1)
    assert values == [0, 1, 2, 3, 4]


@pytest.mark.parametrize(
    "names, epoch",
    [
        (("{}_flux", "{}_flags"), "1970-01-01 00:00:00.0"),
        (("xrs{}_flux", "xrs{}_flag"), "2000-01-01 12:00:00"),
    ],
)
def test_goes(names, epoch):
    out = io.BytesIO()
    with h5py.File(out, "w") as h5:
        h5["time"] = [10.0, 11, 12]
        h5["time"].attrs["units"] = np.bytes_(f"seconds since {epoch} UTC")
        for channel in "ab":
            h5[names[0].format(channel)] = [1e-6, 2e-6, -9999]
            h5[names[1].format(channel)] = [0, 64 if channel == "a" else 0, 0]
    first, (long, short) = light_curves.parse_goes(out.getvalue())
    assert first == datetime.fromisoformat(epoch)
    assert list(long[0]) == [10, 11] and list(short[0]) == [10]


def test_joins_days_across_midnight():
    def day(when):
        return when, [(np.arange(0, 86400, 60), np.full(1440, when.day))]

    minutes = timedelta(minutes=5)
    after = DAY + timedelta(days=1)
    ((seconds, values),) = light_curves.read(day, after - minutes, after + minutes)
    assert list(seconds) == list(range(0, 601, 60)) and list(values) == [9] * 5 + [10] * 6


def test_a_broken_source_is_reported_and_tried_again(monkeypatch):
    def goes(day, satellite):
        return day, [(np.arange(86400), np.arange(1, 86401))] * 2

    def broken(day):
        raise OSError("refused")

    def missing(day):
        raise NoData("none")

    monkeypatch.setattr(light_curves, "goes_day", goes)
    monkeypatch.setattr(light_curves, "rhessi_day", broken)
    monkeypatch.setattr(light_curves, "eve_day", missing)
    times = (DAY + timedelta(hours=h) for h in (6, 7, 8))
    data, expires = light_curves.download(Flare(**flare_row(1, *times, "C1", 1e-6, satellite=15)))
    problems = [s["problem"] for s in data["series"]]
    assert problems == [None, None, "download failed", "no data", "no data"]
    assert expires is not None


def test_eve():
    columns = {
        "SOD": [0.0, 0.25, 0.5],
        "QD": [1.0, 2, -1],
        "CH_26": [3.0, 4, 5],
        "L1C_FLAGS": [0, 32, 0],
    }
    table = fits.BinTableHDU.from_columns(
        [fits.Column(k, "D", array=np.array(v, float)) for k, v in columns.items()]
    )
    out = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(), table]).writeto(out)
    x_ray, ultraviolet = light_curves.parse_eve(gzip.compress(out.getvalue()))
    assert list(x_ray[1]) == [1] and list(ultraviolet[1]) == [3, 5]
