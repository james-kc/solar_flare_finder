from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ObservationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    instrument: str
    status: str = Field(description="observed, not_observed, unknown or not_operational")
    observed_rise: bool | None
    observed_fall: bool | None
    frac_obs: float | None = Field(
        description="0 to 1. Null for XRT, SOT and EIT, and when unknown"
    )
    frac_obs_rise: float | None
    frac_obs_fall: float | None
    flare_flag: bool | None = Field(description="RHESSI only: in the RHESSI flare list")
    images: int | None = Field(
        description="XRT, SOT and EIT only: images taken during the flare. "
        "Null if there were none, only scans, or they were not counted"
    )
    slit_checked: bool | None = Field(
        description="IRIS and EIS only, null for other instruments. Null: not worked out yet, "
        "so the other slit fields are not known. True: worked out, and a null slit_distance "
        "means the distance is unknown"
    )
    slit_distance: float | None = Field(
        description="IRIS and EIS only. Arcsec from the flare's position to the nearest edge "
        "of the raster that was closest, 0 if inside. Null if unknown"
    )
    slit_mode: str | None = Field(
        description="IRIS and EIS only: sit_and_stare or raster. Null when the registry "
        "cannot tell, which for EIS is one raster wider than 2 arcsec"
    )
    slit_seconds: float | None = Field(
        description="IRIS: time per raster from the registry, or per exposure for a "
        "sit-and-stare. EIS: the observation's length divided by its number of rasters, "
        "only for 2 or more rasters. Null otherwise"
    )
    slit_lines: str | None = Field(
        description="IRIS: the spectral windows. EIS: the wavelengths of the study. "
        "Comma separated. Null if the registry does not list them"
    )
    slit_study: str | None = Field(description="EIS only: the study name")
    slit_url: str | None = Field(description="IRIS and EIS: the observation's page")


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
    operational_start: datetime
    operational_end: datetime | None
    needs_pointing: bool
    snapshots: bool
    last_success: datetime | None
    error: str | None
