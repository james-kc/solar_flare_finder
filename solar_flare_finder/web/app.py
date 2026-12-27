from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from solar_flare_finder.core.utils import now
from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.pipeline import light_curves
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import Flare, UpdateRun

from .filters import Search, count, count_unplaced, csv_lines, find
from .schemas import FlareDetail, FlarePage, InstrumentOut, LightCurvesOut

HERE = Path(__file__).parent
PAGE_SIZE = 50
STALE = timedelta(days=2)
# Each download uses about 100 MB of memory and one of the threads that serve pages.
downloads = BoundedSemaphore(2)
LABELS = {
    "start": "From",
    "end": "To",
    "min_class": "Minimum class",
    "position": "Position on the Sun",
    "exclude_approximate": "Leave out approximate positions",
    "min_coverage": "Minimum coverage",
    "observed_by": "Observed by",
    "sort": "Sort",
}

app = FastAPI(
    title="Solar Flare Finder",
    description="Find solar flares that several instruments observed at the same time.",
)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(HERE / "templates")
templates.env.globals["instruments"] = INSTRUMENTS
# The date in the address makes browsers fetch a file again when it changes.
templates.env.globals["static"] = lambda name: (
    f"/static/{name}?v={(HERE / 'static' / name).stat().st_mtime_ns}"
)
sessions = open_database()


def database():
    with sessions() as session:
        yield session


Db = Annotated[Session, Depends(database)]
Filters = Annotated[Search, Query()]
PageNumber = Annotated[int, Query(ge=1, le=100000)]


def get_flare(session: Session, flare_id: int) -> Flare:
    flare = session.get(Flare, flare_id) if flare_id < 10**13 else None
    if not flare:
        raise HTTPException(404, "No such flare")
    return flare


def seconds(time: datetime) -> float:
    return time.replace(tzinfo=UTC).timestamp()


def runs(session: Session) -> dict[str, UpdateRun]:
    return {r.source: r for r in session.scalars(select(UpdateRun))}


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def search_page(request: Request, session: Db, page: PageNumber = 1):
    # Checked here, not by FastAPI, so that a typo shows a message instead of JSON.
    values = dict(request.query_params) | {
        "observed_by": request.query_params.getlist("observed_by")
    }
    values.pop("page", None)
    errors = []
    try:
        search = Search(**values)
    except ValidationError as e:
        search = None
        errors = [
            f"{LABELS.get(x['loc'][0], x['loc'][0])}: {x['msg'].removeprefix('Value error, ')}"
            for x in e.errors()
        ]
    total = count(session, search) if search else 0
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(page, pages)
    if search and not search.exclude_approximate:
        values.pop("exclude_approximate", None)  # "false" would tick the box
    kept = {k: v for k, v in values.items() if v}
    sort = (search and search.sort) or "-peak"
    names = {"peak": "Peak (UTC)", "class": "Class"}
    classes = [
        (
            name,
            urlencode(kept | {"min_class": value}, doseq=True),
            values.get("min_class", "") == value,
        )
        for name, value in (("All", ""), ("C+", "C1"), ("M+", "M1"), ("X", "X1"))
    ]
    newest = session.scalar(select(func.max(Flare.flare_peak)))
    columns = []
    for key in ("peak", "class", *INSTRUMENTS):
        # The first click puts the highest or latest first, and the next one reverses it.
        link = urlencode(kept | {"sort": key if sort == f"-{key}" else f"-{key}"}, doseq=True)
        direction = {f"-{key}": "descending", key: "ascending"}.get(sort)
        columns.append((names.get(key, key), link, direction))
    return templates.TemplateResponse(
        request,
        "search.html",
        {
            "values": values,
            "errors": errors,
            "total": total,
            "unplaced": count_unplaced(session, search) if search else 0,
            "flares": find(session, search, page, PAGE_SIZE) if search else [],
            "page": page,
            "pages": pages,
            "query": urlencode(kept, doseq=True),
            "hidden": parse_qsl(urlencode(kept, doseq=True)),
            "columns": columns,
            "classes": classes,
            "sort": sort,
            "all_flares": session.scalar(select(func.count()).select_from(Flare)),
            "newest": newest,
        },
        status_code=422 if errors else 200,
    )


@app.get("/flares/{flare_id}", response_class=HTMLResponse, include_in_schema=False)
def flare_page(request: Request, session: Db, flare_id: int):
    flare = get_flare(session, flare_id)
    # The same period as the graph, which moves these when it is zoomed.
    left, right = map(seconds, light_curves.time_range(flare))

    def place(start, end=None):
        start, end = seconds(start), seconds(end or start)
        scale = 100 / (right - left)
        return {
            "start": start,
            "end": end,
            "left": round(scale * (start - left), 3),
            "width": round(scale * (end - start), 3),
        }

    bars = {code: [] for code in INSTRUMENTS}
    for w in flare.windows:
        bars[w.instrument].append(place(w.start, w.end))
    times = (flare.flare_start, flare.flare_peak, flare.flare_end)
    came_from = urlsplit(request.headers.get("referer", ""))
    return templates.TemplateResponse(
        request,
        "flare.html",
        {
            "flare": flare,
            "results": flare.results,
            "bars": bars,
            "whole": place(flare.flare_start, flare.flare_end or flare.flare_peak),
            "marks": [place(t) for t in times if t],
            "search": came_from.query if came_from.path == "/" else "",
        },
    )


@app.get("/about", response_class=HTMLResponse, include_in_schema=False)
def about_page(request: Request, session: Db):
    first, last, total = session.execute(
        select(func.min(Flare.flare_peak), func.max(Flare.flare_peak), func.count())
    ).one()
    context = {"runs": runs(session), "first": first, "last": last, "total": total}
    return templates.TemplateResponse(request, "about.html", context)


@app.get("/flares.csv", tags=["data"])
def download(search: Filters):
    """Every matching flare as CSV, with one row per flare."""

    def lines():
        with sessions() as session:
            yield from csv_lines(session, search)

    headers = {"Content-Disposition": 'attachment; filename="solar_flares.csv"'}
    return StreamingResponse(lines(), media_type="text/csv", headers=headers)


class PagedSearch(Search):
    page: int = Query(1, ge=1, le=100000)
    size: int = Query(PAGE_SIZE, ge=1, le=500)


@app.get("/api/flares", response_model=FlarePage, tags=["data"])
def api_flares(session: Db, search: Annotated[PagedSearch, Query()]):
    """Search for flares, newest first unless sorted."""
    return {
        "total": count(session, search),
        "page": search.page,
        "size": search.size,
        "flares": find(session, search, search.page, search.size),
    }


@app.get("/api/flares/{flare_id}", response_model=FlareDetail, tags=["data"])
def api_flare(session: Db, flare_id: int):
    """One flare, with the periods when each instrument was observing it."""
    return get_flare(session, flare_id)


@app.get(
    "/api/flares/{flare_id}/lightcurve",
    response_model=LightCurvesOut,
    responses={503: {"description": "Too many downloads. Try again after Retry-After seconds"}},
    tags=["data"],
)
def api_light_curve(session: Db, flare_id: int):
    """X-ray and extreme-ultraviolet measurements. The first request for a flare is slow."""
    flare = get_flare(session, flare_id)
    data = light_curves.stored(session, flare)
    if data is None:
        if not downloads.acquire(blocking=False):
            raise HTTPException(503, "Busy with other downloads", {"Retry-After": "5"})
        try:
            data = light_curves.save(session, flare)
        finally:
            downloads.release()
    return Response(data, media_type="application/json")


@app.get("/api/instruments", response_model=list[InstrumentOut], tags=["data"])
def api_instruments(session: Db):
    """The instruments, and when their data was last updated."""
    done = runs(session)
    return [
        vars(i.spec)
        | {
            "last_success": getattr(done.get(code), "last_success", None),
            "error": getattr(done.get(code), "error", None),
        }
        for code, i in INSTRUMENTS.items()
    ]


@app.get("/health", include_in_schema=False)
def health(session: Db):
    """For an uptime check: fails if the flare list is out of date."""
    run = runs(session).get("FLARES")
    if not run or not run.last_success or now() - run.last_success > STALE:
        raise HTTPException(503, "The flare list has not been updated for two days")
    return {"status": "ok", "last_success": run.last_success}
