from dataclasses import dataclass, field
from datetime import datetime

OBSERVED = "observed"
NOT_OBSERVED = "not_observed"
UNKNOWN = "unknown"
NOT_OPERATIONAL = "not_operational"
STATUSES = (OBSERVED, NOT_OBSERVED, UNKNOWN, NOT_OPERATIONAL)


@dataclass(frozen=True)
class Window:
    """A period when an instrument was taking data, and where it was pointing.

    Without a pointing, it saw the full Sun.
    """

    start: datetime
    end: datetime
    xcen: float | None = None
    ycen: float | None = None
    xfov: float | None = None
    yfov: float | None = None
    flare_flag: bool = False
    image: bool = False
    """One separate image, so that it is counted. A scan is not one."""

    @property
    def full_sun(self) -> bool:
        return self.xcen is None

    def contains(self, x: float, y: float) -> bool:
        return abs(x - self.xcen) <= self.xfov / 2 and abs(y - self.ycen) <= self.yfov / 2


@dataclass
class InstrumentObservation:
    """Whether one instrument observed one flare.

    Fractions are None when the status is unknown or not_operational, and always
    None for instruments that take snapshots.
    """

    status: str
    observed_rise: bool | None = None
    observed_fall: bool | None = None
    frac_obs: float | None = None
    frac_obs_rise: float | None = None
    frac_obs_fall: float | None = None
    flare_flag: bool | None = None
    hidden: bool | None = None
    """STIX only: behind the Sun as seen from Solar Orbiter, so it is not in the list either."""
    images: int | None = None
    """How many separate images were taken, or None if there were none to count."""
    spans: list = field(default_factory=list)
    """[start, end] periods within the flare that were observed."""
