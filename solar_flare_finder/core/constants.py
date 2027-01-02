"""
Global constants and schema definitions for solar_flare_finder.

This module defines:
- Database table and column contracts
- Instrument capabilities
- Flare classification metadata

All values here should be treated as READ-ONLY.
"""

from dataclasses import dataclass
from datetime import datetime

########################
# FLARE CLASSIFICATION #
########################

# Order used for sorting / comparison
FLARE_CLASS_ORDER = ["A", "B", "C", "M", "X"]

# Minimum peak flux (W m^-2) for each GOES class
FLARE_CLASS_MIN_FLUX = {
    "A": 1e-8,
    "B": 1e-7,
    "C": 1e-6,
    "M": 1e-5,
    "X": 1e-4,
}


###################
# DATABASE TABLES #
###################

# Flare lists whose flare_flag means "in this list", as RHESSI's does.
DETECTION_LISTS = ("STIX",)  # must match the instruments with detections_only

FLARES_TABLE = "flares"
INSTRUMENT_OBS_TABLE = "instrument_observations"
WINDOWS_TABLE = "observation_windows"
UPDATE_RUNS_TABLE = "update_runs"
LIGHT_CURVES_TABLE = "light_curves"


############################
# INSTRUMENT SPECIFICATION #
############################


@dataclass(frozen=True)
class InstrumentSpec:
    """
    Defines the observational capabilities and operational lifetime of an instrument.
    """

    code: str
    mission: str
    operational_start: datetime
    operational_end: datetime | None
    needs_pointing: bool = False
    """The field of view is smaller than the Sun, so the flare position matters."""
    snapshots: bool = False
    """Takes separate exposures, so the fraction of time covered is not meaningful."""
    has_flare_flag: bool = False
    detections_only: bool = False
    """A list of detections, not observing time: results are listed or unknown, never a share."""

    def operating(self, time: datetime) -> bool:
        return self.operational_start <= time and (
            self.operational_end is None or time <= self.operational_end
        )
