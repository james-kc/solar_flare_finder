"""Search options shared by the pages, the API and the CSV download."""

import csv
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, PrivateAttr, field_validator
from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.orm import selectinload

from solar_flare_finder.core.constants import FLARE_CLASS_MIN_FLUX
from solar_flare_finder.core.matching import flare_period, observing_time, shared_time
from solar_flare_finder.core.observation import NOT_OBSERVED, OBSERVED
from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.storage.models import Flare, Observation, ObservationWindow

# An HTML form sends an empty string for a field that was left blank.
Blank = BeforeValidator(lambda v: None if v == "" else v)

# Arcsec from the centre of the Sun. 480 and 831.38 are 30 and 60 degrees from the centre.
# shortcut: takes the Sun's radius as 960 all year, off by up to 2%. Use the date if that matters.
POSITIONS = {"centre": (0, 480), "middle": (480, 831.38), "limb": (831.38, float("inf"))}

CSV_BATCH = 1000

FLARE_COLUMNS = (
    "id",
    "flare_start",
    "flare_peak",
    "flare_end",
    "class_",
    "peak_flux",
    "noaa_ar",
    "hpc_x",
    "hpc_y",
    "position_source",
    "provisional",
)
OBSERVATION_COLUMNS = (
    "status",
    "frac_obs",
    "frac_obs_rise",
    "frac_obs_fall",
    "observed_rise",
    "observed_fall",
    "images",
)
# Only IRIS and EIS have these, so the other instruments get no columns for them.
SLIT_COLUMNS = (
    "slit_checked",
    "slit_distance",
    "slit_mode",
    "slit_seconds",
    "slit_lines",
    "slit_study",
    "slit_url",
)


def columns(code: str) -> tuple[str, ...]:
    return OBSERVATION_COLUMNS + (SLIT_COLUMNS if INSTRUMENTS[code].spec.has_slit else ())


def class_flux(goes_class: str) -> float:
    """M1.5 -> 1.5e-5 W/m2. A letter alone means the bottom of that class."""
    letter, number = goes_class[:1].upper(), goes_class[1:] or "1"
    if letter not in FLARE_CLASS_MIN_FLUX:
        raise ValueError("must look like C, M1.5 or X2")
    return FLARE_CLASS_MIN_FLUX[letter] * float(number)


class Search(BaseModel):
    start: Annotated[date | None, Blank] = Field(None, description="First day (UTC)")
    end: Annotated[date | None, Blank] = Field(
        None, lt=date.max, description="Last day, inclusive (UTC)"
    )
    min_class: Annotated[str | None, Blank] = Field(None, description="For example C, M1.5 or X2")
    position: Annotated[Literal[tuple(POSITIONS)] | None, Blank] = Field(
        None,
        description="Angle from the centre of the Sun: centre is under 30 degrees, middle is "
        "30 to 60, and limb is over 60 or beyond the edge. Leaves out unknown positions.",
    )
    exclude_approximate: bool = Field(
        False, description="Leave out unknown positions and those from the GOES X-ray sensor (XRS)"
    )
    observed_by: list[str] = Field(
        [], description="Only flares that every one of these instruments observed"
    )
    min_coverage: Annotated[float, BeforeValidator(lambda v: 0 if v == "" else v)] = Field(
        0,
        ge=0,
        le=100,
        description="Least percentage of the flare that each chosen instrument covered. "
        "Ignored for XRT, SOT and EIT, which take separate images.",
    )
    min_rise_coverage: Annotated[float, BeforeValidator(lambda v: 0 if v == "" else v)] = Field(
        0,
        ge=0,
        le=100,
        description="Least percentage of the rise (start to peak) that each chosen instrument "
        "covered. XRT, SOT and EIT, which take separate images, must have observed during it.",
    )

    shared_minutes: Annotated[float, BeforeValidator(lambda v: 0 if v == "" else v)] = Field(
        0,
        ge=0,
        le=1440,  # a day. The longest flare in the database lasts 238 minutes.
        allow_inf_nan=False,
        description="Least minutes that every chosen instrument was observing at the same time. "
        "Needs two or more instruments, otherwise it is ignored. Gaps under two minutes count as "
        "observing. XRT, SOT and EIT count each image from a minute before it to a minute after.",
    )

    sort: Annotated[str | None, Blank] = Field(
        None,
        description="peak, class or an instrument, with - in front for highest or latest first. "
        "Instruments sort by coverage, except XRT, SOT and EIT, which sort by number of images. "
        "Unknown, not checked yet and not operational are always last.",
    )

    @field_validator("sort")
    @classmethod
    def known_sort(cls, value):
        if value and value.removeprefix("-") not in ("peak", "class", *INSTRUMENTS):
            raise ValueError(f"use peak, class, {', '.join(INSTRUMENTS)}")
        return value

    @field_validator("min_class")
    @classmethod
    def known_class(cls, value):
        if value:
            class_flux(value)
        return value

    @field_validator("observed_by")
    @classmethod
    def known_instruments(cls, value):
        for code in value:
            if code not in INSTRUMENTS:
                raise ValueError(f"unknown instrument {code}, use {', '.join(INSTRUMENTS)}")
        return list(dict.fromkeys(value))  # each one adds a subquery, so repeats would be slow

    # Worked out once per request, since the page asks for the count and the results.
    _shared: dict = PrivateAttr(default_factory=dict)

    @property
    def timed(self) -> bool:
        """Whether the shared-time option applies, which needs two or more instruments."""
        return self.shared_minutes > 0 and len(self.observed_by) >= 2

    def apply(self, query: Select) -> Select:
        if self.start:
            query = query.where(Flare.flare_peak >= self.start)
        if self.end:
            query = query.where(Flare.flare_peak < self.end + timedelta(days=1))
        if self.min_class:
            query = query.where(Flare.peak_flux >= class_flux(self.min_class))
        if self.position:
            low, high = POSITIONS[self.position]
            squared = Flare.hpc_x * Flare.hpc_x + Flare.hpc_y * Flare.hpc_y
            query = query.where(squared >= low**2, squared < high**2)
        if self.exclude_approximate:
            query = query.where(Flare.hpc_x.is_not(None), Flare.position_source != "XRS")
        for code in self.observed_by:
            wanted = [Observation.instrument == code, Observation.status == OBSERVED]
            if self.min_coverage:
                wanted.append(
                    or_(
                        Observation.frac_obs.is_(None),
                        Observation.frac_obs >= self.min_coverage / 100,
                    )
                )
            if self.min_rise_coverage:
                # Separate images are stored only as a yes or no for the rise, not as a fraction.
                if INSTRUMENTS[code].spec.snapshots:
                    wanted.append(Observation.observed_rise.is_(True))
                else:
                    wanted.append(Observation.frac_obs_rise >= self.min_rise_coverage / 100)
            query = query.where(Flare.id.in_(select(Observation.flare_id).where(*wanted)))
        return query

    def order(self, query: Select, default: str) -> Select:
        key = self.sort or default
        name = key.removeprefix("-")
        if name in INSTRUMENTS:
            query = query.outerjoin(
                Observation, and_(Observation.flare_id == Flare.id, Observation.instrument == name)
            )
            column = case(
                # Snapshot instruments have no fraction, so they sort by number of images. Without
                # a number, 0.5 puts them between not observed and one image.
                (
                    Observation.status == OBSERVED,
                    func.coalesce(Observation.frac_obs, Observation.images, 0.5),
                ),
                (Observation.status == NOT_OBSERVED, 0),
            )
        else:
            column = {"peak": Flare.flare_peak, "class": Flare.peak_flux}[name]
        column = column.desc() if key.startswith("-") else column.asc()
        return query.order_by(column.nulls_last(), Flare.flare_peak.desc(), Flare.id.desc())


def shared_ids(session, search: Search, default: str) -> list[int]:
    """Matching flare ids, in order, where every chosen instrument observed together long enough."""
    key = (search.model_dump_json(), default)
    if key not in search._shared:
        search._shared[key] = _shared_ids(session, search, default)
    return search._shared[key]


def _shared_ids(session, search: Search, default: str) -> list[int]:
    query = search.order(
        search.apply(select(Flare.id, Flare.flare_start, Flare.flare_peak, Flare.flare_end)),
        default,
    )
    flares = session.execute(query).all()
    # Only the windows of flares that match, so that the rest of the table is not read.
    windows = select(
        ObservationWindow.flare_id,
        ObservationWindow.instrument,
        ObservationWindow.start,
        ObservationWindow.end,
    ).where(
        ObservationWindow.instrument.in_(search.observed_by),
        ObservationWindow.flare_id.in_(search.apply(select(Flare.id))),
    )
    spans = defaultdict(lambda: defaultdict(list))
    for flare_id, code, a, b in session.execute(windows):
        spans[flare_id][code].append([a, b])
    out = []
    for flare_id, flare_start, flare_peak, flare_end in flares:
        period = flare_period(flare_start, flare_peak, flare_end)
        if not period:
            continue
        lines = {
            code: observing_time(spans[flare_id][code], *period, INSTRUMENTS[code].spec.snapshots)
            for code in search.observed_by
        }
        if shared_time(lines) >= timedelta(minutes=search.shared_minutes):
            out.append(flare_id)
    return out


def count(session, search: Search) -> int:
    if search.timed:
        return len(shared_ids(session, search, "-peak"))
    return session.scalar(search.apply(select(func.count()).select_from(Flare)))


def count_unplaced(session, search: Search) -> int:
    """Flares that a position filter hides only because their position is unknown."""
    if not (search.position or search.exclude_approximate):
        return 0
    others = search.model_copy(update={"position": None, "exclude_approximate": False})
    if search.timed:
        kept = set(shared_ids(session, others, "-peak"))
        unknown = session.scalars(others.apply(select(Flare.id)).where(Flare.hpc_x.is_(None)))
        return sum(id in kept for id in unknown)
    query = others.apply(select(func.count()).select_from(Flare))
    return session.scalar(query.where(Flare.hpc_x.is_(None)))


def find(session, search: Search, page: int, size: int) -> list[Flare]:
    if search.timed:
        ids = shared_ids(session, search, "-peak")[(page - 1) * size : page * size]
        flares = session.scalars(
            select(Flare).where(Flare.id.in_(ids)).options(selectinload(Flare.observations))
        ).all()
        by_id = {flare.id: flare for flare in flares}
        return [by_id[id] for id in ids if id in by_id]
    query = search.apply(select(Flare)).options(selectinload(Flare.observations))
    query = search.order(query, default="-peak")
    return session.scalars(query.offset((page - 1) * size).limit(size)).all()


def best(session, first: int, size: int, strong: bool = False) -> list[Flare]:
    """Checked flares, most instruments first. With strong, only C class and above."""
    observed = func.count(case((Observation.status == OBSERVED, 1)))
    # shortcut: counts every flare for each page, 0.5 s with all of them. Store it if that grows.
    counts = select(Observation.flare_id, observed.label("n")).group_by(Observation.flare_id)
    counts = counts.subquery()
    query = select(Flare).join(counts, counts.c.flare_id == Flare.id)
    if strong:
        query = query.where(Flare.class_letter.in_(("C", "M", "X")))
    query = query.order_by(
        counts.c.n.desc(), Flare.peak_flux.desc(), Flare.flare_peak.desc(), Flare.id.desc()
    ).options(selectinload(Flare.observations), selectinload(Flare.windows))
    return session.scalars(query.offset(first).limit(size)).all()


class _Echo:
    def write(self, value):
        return value


def csv_lines(sessions, search: Search):
    """The matching flares as CSV, one row per flare, oldest first unless sorted.

    Yields many rows at a time, and never while a session is open: a visitor who stops
    reading would keep its connection, and a few of those would stop the whole site.
    """
    writer = csv.writer(_Echo(), lineterminator="\n")
    names = [f"{code}_{column}" for code in INSTRUMENTS for column in columns(code)]
    yield writer.writerow([c.strip("_") for c in FLARE_COLUMNS] + names + ["RHESSI_flare_flag"])

    def cell(value):
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, datetime):
            return value.isoformat()
        return round(value, 5) if isinstance(value, float) and abs(value) > 0.01 else value

    def line(flare):
        by_code = flare.results
        row = [cell(getattr(flare, c)) for c in FLARE_COLUMNS]
        for code in INSTRUMENTS:
            row += [cell(getattr(by_code.get(code), c, None)) for c in columns(code)]
        row.append(cell(getattr(by_code.get("RHESSI"), "flare_flag", None)))
        return writer.writerow(row)

    with sessions() as session:
        if search.timed:
            ids = shared_ids(session, search, "peak")
        else:
            ids = session.scalars(
                search.order(search.apply(select(Flare.id)), default="peak")
            ).all()
    for i in range(0, len(ids), CSV_BATCH):
        batch = ids[i : i + CSV_BATCH]
        query = select(Flare).where(Flare.id.in_(batch)).options(selectinload(Flare.observations))
        with sessions() as session:
            lines = {flare.id: line(flare) for flare in session.scalars(query)}
        # An update can remove a flare during the download.
        yield "".join(lines[id] for id in batch if id in lines)
