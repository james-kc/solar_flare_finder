from datetime import timedelta
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated
from urllib.parse import parse_qsl, urlencode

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

from .filters import Search, count, csv_lines, find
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
    kept = {k: v for k, v in values.items() if v}
    sort = (search and search.sort) or "-peak"
    columns = []
    for key in ("peak", "class", *INSTRUMENTS):
        # The first click puts the highest or latest first, and the next one reverses it.
        link = urlencode(kept | {"sort": key if sort == f"-{key}" else f"-{key}"}, doseq=True)
        direction = {f"-{key}": "descending", key: "ascending"}.get(sort)
        label = {"peak": "Peak (UTC)", "class": "Class"}.get(key, key)
        columns.append((label, link, direction))
    return templates.TemplateResponse(
        request,
        "search.html",
        {
            "values": values,
            "errors": errors,
            "total": total,
            "flares": find(session, search, page, PAGE_SIZE) if search else [],
            "page": page,
            "pages": pages,
            "query": urlencode(kept, doseq=True),
            "hidden": parse_qsl(urlencode(kept, doseq=True)),
            "columns": columns,
        },
        status_code=422 if errors else 200,
    )


@app.get("/flares/{flare_id}", response_class=HTMLResponse, include_in_schema=False)
def flare_page(request: Request, session: Db, flare_id: int):
    flare = get_flare(session, flare_id)
    end = flare.flare_end or flare.flare_peak
    # Windows are cut to the flare, which is widened by a minute if a phase has no length.
    left = min([flare.flare_start, *(w.start for w in flare.windows)])
    right = max([end, *(w.end for w in flare.windows)])
    length = (right - left).total_seconds() or 1

    def percent(time):
        return round(100 * (time - left).total_seconds() / length, 3)

    bars = {code: [] for code in INSTRUMENTS}
    for w in flare.windows:
        bars[w.instrument].append((percent(w.start), percent(w.end) - percent(w.start)))
    return templates.TemplateResponse(
        request,
        "flare.html",
        {
            "flare": flare,
            "results": flare.results,
            "bars": bars,
            "peak": percent(flare.flare_peak),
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
