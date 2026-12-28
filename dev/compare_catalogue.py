"""Compare the database with the original IDL catalogue, instrument by instrument.

Usage: python dev/compare_catalogue.py 2013-11-01 2013-12-01
"""

import sys

import pandas as pd
from sqlalchemy import select

from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import Flare

start, end = map(pd.Timestamp, sys.argv[1:3])
old = pd.read_csv("instr_observed_flare_list.csv")
for column in ("FLARE_START", "FLARE_PEAK", "FLARE_END"):
    old[column] = pd.to_datetime(old[column], format="mixed")
old = old[old.FLARE_PEAK.between(start, end) & (old.RSI_OBSERVED != 255)]
old = old[(old.AIA_XCEN != 0) | (old.AIA_YCEN != 0)]  # (0, 0) meant unknown

with open_database()() as session:
    flares = session.scalars(select(Flare).where(Flare.flare_peak.between(start, end))).all()
    pairs = []
    for _, o in old.iterrows():
        # The peaks differ because NOAA reprocessed the data.
        during = [f for f in flares if f.flare_end and f.flare_start <= o.FLARE_PEAK <= f.flare_end]
        if during:
            f = min(during, key=lambda f: abs(f.flare_peak - o.FLARE_PEAK))
            pairs.append((o, f, f.results))
print(f"{len(old)} usable old flares, {len(flares)} new, {len(pairs)} matched")

for code in INSTRUMENTS:
    name = {"RHESSI": "RSI"}.get(code, code)
    if f"{name}_OBSERVED" not in old:
        continue
    both = [(o, f, r[code]) for o, f, r in pairs if code in r]
    known = [x for x in both if x[2].status in ("observed", "not_observed")]
    differ = [x for x in known if (x[2].status == "observed") != bool(x[0][f"{name}_OBSERVED"])]
    gained = sum(x[2].status == "observed" for x in differ)
    line = (
        f"{code:7} agree {len(known) - len(differ)}/{len(known)}, unknown {len(both) - len(known)}"
    )
    line += f", only new {gained}, only old {len(differ) - gained}"
    if f"{name}_FRAC_OBS" in old and known:
        gap = pd.Series([abs(x[2].frac_obs - x[0][f"{name}_FRAC_OBS"]) for x in known])
        line += f", fraction within 0.1: {(gap < 0.1).mean():.0%}"
    if code == "RHESSI":
        same = sum(x[2].flare_flag == bool(x[0].RSI_FLARE_TRIGGERED) for x in known)
        line += f", flare flag agrees {same}/{len(known)}"
    print(line)
    if "-v" in sys.argv:
        for o, f, r in differ:
            print(
                "   ",
                f.id,
                "old",
                o.FLARE_START,
                o.FLARE_END,
                "new",
                f.flare_start,
                f.flare_end,
                r.status,
                "old xy",
                o.AIA_XCEN,
                o.AIA_YCEN,
                "new xy",
                f.hpc_x,
                f.hpc_y,
                f.position_source,
            )
