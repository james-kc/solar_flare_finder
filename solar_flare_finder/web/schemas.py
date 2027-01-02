from datetime import datetime

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class ObservationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    instrument: str
    status: str = Field(
        validation_alias=AliasChoices("shown_status", "status"),
        description="observed, not_observed, unknown or not_operational. "
        "STIX only: listed (in the STIX flare list), or hidden (behind the Sun as seen from "
        "Solar Orbiter, so not seen by STIX)",
    )
    observed_rise: bool | None
    observed_fall: bool | None
    frac_obs: float | None = Field(
        description="0 to 1. Null for XRT, SOT, EIT and STIX, and when unknown"
    )
    frac_obs_rise: float | None
    frac_obs_fall: float | None
    flare_flag: bool | None = Field(
        description="RHESSI and STIX only: in that instrument's flare list"
    )
    images: int | None = Field(
        description="XRT, SOT and EIT only: images taken during the flare. "
        "Null if there were none, only scans, or they were not counted"
    )


class FlareOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    flare_start: datetime
    flare_peak: datetime
    flare_end: datetime | None
    goes_class: str = Field(validation_alias="class_")
    peak_flux: float = Field(description="W/m2")
    noaa_ar: int | None
    hpc_x: float | None = Field(description="Helioprojective arcsec")
    hpc_y: float | None
    position_source: str | None = Field(
        description="HEK, SWPC, RHESSI or XRS, in order of preference"
    )
    provisional: bool
    observations: list[ObservationOut]


class WindowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    instrument: str
    start: datetime
    end: datetime


class FlareDetail(FlareOut):
    windows: list[WindowOut]


class CurveOut(BaseModel):
    name: str
    unit: str
    problem: str | None = Field(description="Why there is no data, or null")
    seconds: list[float] = Field(description="Seconds after start")
    values: list[float | None] = Field(description="Averages. Null marks a gap")


class LightCurvesOut(BaseModel):
    flare_id: int
    start: datetime
    end: datetime
    series: list[CurveOut]


class FlarePage(BaseModel):
    total: int
    page: int
    size: int
    flares: list[FlareOut]


class InstrumentOut(BaseModel):
    code: str
    detections_only: bool = Field(
        description="STIX only: its flare list says which flares were detected, not when it was "
        "watching, so it gives no coverage"
    )
    operational_start: datetime
    operational_end: datetime | None
    needs_pointing: bool
    snapshots: bool
    last_success: datetime | None
    error: str | None
