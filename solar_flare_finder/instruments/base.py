from abc import ABC, abstractmethod
from datetime import datetime, timedelta

from solar_flare_finder.core import InstrumentSpec, Window


class NoData(Exception):
    """The source has nothing for this date, so nobody can say what was observed."""


class Instrument(ABC):
    spec: InstrumentSpec
    recheck = True
    """Look at recent flares again every day, even if there is already a result."""

    @abstractmethod
    def windows(self, start: datetime, end: datetime) -> list[Window]:
        """Every period between start and end when the instrument was taking data.

        Extra windows outside start -> end are allowed. Raise NoData if the
        source has not published this period.
        """


def days(start: datetime, end: datetime) -> list[datetime]:
    """Midnight of every day touched by start -> end."""
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    while day <= end:
        out.append(day)
        day += timedelta(days=1)
    return out
