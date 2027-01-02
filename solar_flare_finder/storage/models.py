"""
SQLAlchemy ORM models for solar_flare_finder.

These models map directly to the SQL tables and should contain
NO pipeline or business logic.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship

from solar_flare_finder.core.constants import (
    DETECTION_LISTS,
    FLARES_TABLE,
    INSTRUMENT_OBS_TABLE,
    LIGHT_CURVES_TABLE,
    UPDATE_RUNS_TABLE,
    WINDOWS_TABLE,
)
from solar_flare_finder.core.observation import STATUSES, UNKNOWN

Base = declarative_base()


class Flare(Base):
    __tablename__ = FLARES_TABLE

    # NOAA flare_id, which is the start time as YYYYMMDDhhmm
    id = Column(BigInteger, primary_key=True, autoincrement=False)

    flare_start = Column(DateTime, nullable=False, index=True)
    flare_peak = Column(DateTime, nullable=False, index=True)
    flare_end = Column(DateTime, nullable=True)

    # GOES classification
    class_ = Column("class", String, nullable=False)
    class_letter = Column(String(1), nullable=False)
    class_mag = Column(Float, nullable=False)
    peak_flux = Column(Float, nullable=False, index=True)

    # The GOES satellite that NOAA used, such as 15
    satellite = Column(Integer, nullable=True)

    noaa_ar = Column(Integer, nullable=True, index=True)

    # Helioprojective coordinates (arcsec). NULL when unknown, never (0, 0).
    hpc_x = Column(Float, nullable=True)
    hpc_y = Column(Float, nullable=True)
    position_source = Column(String, nullable=True)

    # True until the flare appears in NOAA's merged flare report
    provisional = Column(Boolean, nullable=False, default=False)

    observations = relationship(
        "Observation", back_populates="flare", cascade="all, delete-orphan", passive_deletes=True
    )
    windows = relationship("ObservationWindow", cascade="all, delete-orphan", passive_deletes=True)

    @property
    def results(self) -> dict:
        """The observations by instrument code."""
        return {o.instrument: o for o in self.observations}


class Observation(Base):
    __tablename__ = INSTRUMENT_OBS_TABLE

    id = Column(Integer, primary_key=True)
    flare_id = Column(
        BigInteger, ForeignKey(f"{FLARES_TABLE}.id", ondelete="CASCADE"), nullable=False
    )
    instrument = Column(String, nullable=False)

    status = Column(String, nullable=False)
    observed_rise = Column(Boolean, nullable=True)
    observed_fall = Column(Boolean, nullable=True)
    frac_obs = Column(Float, nullable=True)
    frac_obs_rise = Column(Float, nullable=True)
    frac_obs_fall = Column(Float, nullable=True)
    flare_flag = Column(Boolean, nullable=True)
    # STIX only. NULL until worked out, and in results stored before this column existed.
    hidden = Column(Boolean, nullable=True)
    # NULL for scans, for instruments that do not take separate images, and in older results
    images = Column(Integer, nullable=True)

    flare = relationship("Flare", back_populates="observations")

    @property
    def listed(self) -> bool:
        """In a detection list such as STIX's. Stored as unknown, with flare_flag set."""
        return (
            self.instrument in DETECTION_LISTS and self.status == UNKNOWN and bool(self.flare_flag)
        )

    @property
    def shown_status(self) -> str:
        """The status visitors see, which adds "listed" and "hidden" to the stored four."""
        if self.listed:
            return "listed"
        return "hidden" if self.hidden else self.status

    __table_args__ = (
        UniqueConstraint("flare_id", "instrument", name="uq_flare_instrument"),
        CheckConstraint(f"status IN {STATUSES}", name="ck_status"),
        CheckConstraint("frac_obs BETWEEN 0 AND 1", name="ck_frac_obs"),
        Index("ix_obs_instrument_status", "instrument", "status"),
    )


class ObservationWindow(Base):
    """When an instrument was observing a flare. Used to draw the timeline."""

    __tablename__ = WINDOWS_TABLE

    id = Column(Integer, primary_key=True)
    flare_id = Column(
        BigInteger,
        ForeignKey(f"{FLARES_TABLE}.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument = Column(String, nullable=False)
    start = Column(DateTime, nullable=False)
    end = Column(DateTime, nullable=False)


class LightCurve(Base):
    """The measurements drawn on a flare's page, kept after the first visit."""

    __tablename__ = LIGHT_CURVES_TABLE

    flare_id = Column(
        BigInteger, ForeignKey(f"{FLARES_TABLE}.id", ondelete="CASCADE"), primary_key=True
    )
    data = Column(String, nullable=False)  # JSON, as the API returns it
    expires = Column(DateTime, nullable=True)  # NULL when nothing more is expected


class UpdateRun(Base):
    """The latest result for each source: the flare list and each instrument."""

    __tablename__ = UPDATE_RUNS_TABLE

    source = Column(String, primary_key=True)
    last_attempt = Column(DateTime, nullable=False)
    last_success = Column(DateTime, nullable=True)
    error = Column(String, nullable=True)
