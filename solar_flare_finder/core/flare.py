from dataclasses import dataclass
from datetime import datetime


@dataclass
class SolarFlare:
    """The timing and position of a flare. All times are UTC without a timezone."""

    start: datetime
    peak: datetime
    end: datetime | None
    """None when the source list gives no end time."""
    loc_x: float | None = None
    """Helioprojective X (arcsec), or None when unknown."""
    loc_y: float | None = None
    """Helioprojective Y (arcsec), or None when unknown."""
