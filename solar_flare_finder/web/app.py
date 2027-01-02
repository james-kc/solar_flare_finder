from collections import Counter
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Annotated
from urllib.parse import parse_qsl, urlencode, urlsplit

from anyio import CapacityLimiter, to_thread
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.datastructures import MutableHeaders

from solar_flare_finder.core.matching import all_at_once, by_instrument, flare_period
from solar_flare_finder.core.observation import LISTED
from solar_flare_finder.core.utils import now
from solar_flare_finder.instruments import INSTRUMENTS, MISSIONS
from solar_flare_finder.pipeline import light_curves
from solar_flare_finder.storage.db import open_database
from solar_flare_finder.storage.models import Flare, Observation, UpdateRun

from .filters import Search, best, count, count_unplaced, csv_lines, find
from .schemas import FlareDetail, FlarePage, InstrumentOut, LightCurvesOut

HERE = Path(__file__).parent
PAGE_SIZE = 50
TOP = 20
STALE = timedelta(days=2)
# Each download uses about 100 MB of memory and one of the threads that serve pages.
downloads = BoundedSemaphore(2)
# CSV downloads take turns on their own threads, so that many at once cannot hold up the pages.
csv_threads = CapacityLimiter(2)
# New downloads that one visitor can start in an hour, so that a crawler cannot flood the archives.
HOURLY_DOWNLOADS = 60
HOURLY_DOWNLOADS_ALL = 300  # by everyone together
started: dict[datetime, Counter] = {}
counting = Lock()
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
    docs_url=None,  # served below, without scripts from another site
    redoc_url=None,
    redirect_slashes=False,  # they would go to whatever site name the visitor sent
)


class SecurityHeaders:
    """Added to every response. Not @app.middleware, which gets in the way of streaming."""

    # The bars and shaded cells are placed with style attributes.
    POLICY = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'"
    )

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Content-Security-Policy", self.POLICY)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                # The flare page needs it for the way back to the results.
                headers["Referrer-Policy"] = "same-origin"
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(SecurityHeaders)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(HERE / "templates")
templates.env.globals["instruments"] = INSTRUMENTS
# The date in the address makes browsers fetch a file again when it changes.
templates.env.globals["static"] = lambda name: (
    f"/static/{name}?v={(HERE / 'static' / name).stat().st_mtime_ns}"
)


def states(flare: Flare, codes: list[str]) -> dict[str, str]:
    """What to say about each instrument. Operating dates count even without a result."""
    found = flare.results
    return {
        code: "not operating"
        if not INSTRUMENTS[code].spec.operating(flare.flare_peak)
        else found[code].status.replace("_", " ").replace("operational", "operating")
        if code in found
        else "not checked yet"
        for code in codes
    }


templates.env.globals["states"] = states
sessions = open_database()


def database():
    with sessions() as session:
        yield session


Db = Annotated[Session, Depends(database)]
Filters = Annotated[Search, Query()]
PageNumber = Annotated[int, Query(ge=1, le=100000)]


def get_flare(session: Session, flare_id: int) -> Flare:
    flare = session.get(Flare, flare_id) if 0 < flare_id < 10**13 else None
    if not flare:
        raise HTTPException(404, "No such flare")
    return flare


def seconds(time: datetime) -> float:
    return time.replace(tzinfo=UTC).timestamp()


def closest_to_peak(periods: list, peak: datetime) -> tuple:
    """The period closest to the flare's peak, and how to describe it."""
    closest = min(periods, key=lambda p: max(p.start - peak, peak - p.end, timedelta(0)))
    if closest.start <= peak <= closest.end:
        return closest, "covers the peak"
    after = closest.start > peak
    # Between the times as the page shows them, which are without seconds.
    time, peak = (
        t.replace(second=0, microsecond=0) for t in (closest.start if after else closest.end, peak)
    )
    minutes = abs(time - peak) // timedelta(minutes=1)
    gap = f"{minutes} minute{'' if minutes == 1 else 's'}" if minutes else "less than a minute"
    return closest, f"closest to the peak, {gap} {'after' if after else 'before'}"


def runs(session: Session) -> dict[str, UpdateRun]:
    return {r.source: r for r in session.scalars(select(UpdateRun))}


def over_limit(visitor: str) -> bool:
    """Count a new download, unless this visitor or everyone together had too many this hour."""
    hour = now().replace(minute=0, second=0, microsecond=0)
    with counting:
        if hour not in started:
            started.clear()
            started[hour] = Counter()
        counts = started[hour]
        if counts[visitor] >= HOURLY_DOWNLOADS or counts.total() >= HOURLY_DOWNLOADS_ALL:
            return True
        counts[visitor] += 1
        return False


@app.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots():
    return "User-agent: *\nDisallow: /api/\nDisallow: /flares.csv\n"


@app.get("/docs", include_in_schema=False)
def docs_page():
    static = templates.env.globals["static"]
    page = get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title="API – Solar Flare Finder",
        swagger_js_url=static("swagger/swagger-ui-bundle.js"),
        swagger_css_url=static("swagger/swagger-ui.css"),
        swagger_favicon_url=static("logo.svg"),
    )
    # It starts from a script inside the page, which nothing from a visitor can reach.
    page.headers["Content-Security-Policy"] = SecurityHeaders.POLICY.replace(
        "script-src 'self'", "script-src 'self' 'unsafe-inline'"
    )
    return page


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
    if search:
        values["observed_by"] = search.observed_by  # without repeats
    # Only how the table looks, so it is not part of the search.
    asked = request.query_params.getlist("open")
    values["open"] = [name for name in MISSIONS if name in asked]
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
    flares = find(session, search, page, PAGE_SIZE) if search else []
    headings = {}
    for key in ("peak", "class", *INSTRUMENTS):
        # The first click puts the highest or latest first, and the next one reverses it.
        link = urlencode(kept | {"sort": key if sort == f"-{key}" else f"-{key}"}, doseq=True)
        direction = {f"-{key}": "descending", key: "ascending"}.get(sort)
        headings[key] = (names.get(key, key), link, direction)
    missions = []
    for name, codes in MISSIONS.items():
        specs = [INSTRUMENTS[code].spec for code in codes]
        if not any(spec.operating(flare.flare_peak) for flare in flares for spec in specs):
            continue
        others = [n for n in values["open"] if n != name]
        toggled = others if name in values["open"] else [*others, name]
        # Without empty lists, which would leave a stray "open=" behind.
        link = {k: v for k, v in (kept | {"open": toggled, "page": page}).items() if v}
        filtered = any(code in values["observed_by"] for code in codes)
        missions.append(
            {
                "name": name,
                "codes": codes,
                "open": len(codes) == 1 or filtered or name in values["open"],
                "filtered": filtered,  # so it cannot be closed
                "link": urlencode(link, doseq=True),
            }
        )
    return templates.TemplateResponse(
        request,
        "search.html",
        {
            "values": values,
            "errors": errors,
            "total": total,
            "unplaced": count_unplaced(session, search) if search else 0,
            "flares": flares,
            "page": page,
            "pages": pages,
            "query": urlencode(kept, doseq=True),
            "hidden": parse_qsl(urlencode(kept, doseq=True)),
            "headings": headings,
            "missions": missions,
            "opened": [m for m in missions if m["open"] and len(m["codes"]) > 1],
            "width": sum(len(m["codes"]) if m["open"] else 1 for m in missions),
            "classes": classes,
            "sort": sort,
            "all_flares": session.scalar(select(func.count()).select_from(Flare)),
            "newest": newest,
        },
        status_code=422 if errors else 200,
    )


def ranked(flare: Flare) -> dict:
    """What the best observed pages say about a flare. Places are percentages of its duration."""
    # Flare lists are left out of the count, as they show detections, not observing time.
    found = states(flare, [c for c, i in INSTRUMENTS.items() if not i.spec.detections_only])
    row = {
        "flare": flare,
        "names": [code for code, state in found.items() if state == "observed"],
        # A missing result could only raise the number.
        "at_least": not {"unknown", "not checked yet"}.isdisjoint(found.values()),
        "listed": [code for code, o in flare.results.items() if o.status == LISTED],
    }
    period = flare_period(flare.flare_start, flare.flare_peak, flare.flare_end)
    if not period:
        return row
    start, end = period

    def place(a, b):
        left, width = (a - start) / (end - start), (b - a) / (end - start)
        return {"left": round(100 * left, 2), "width": round(100 * width, 2)}

    lines = by_instrument(flare.windows, start, end)
    return row | {
        "periods": [place(*s) for s in all_at_once(lines)],
        "lines": {name: [place(*s) for s in spans] for name, spans in lines.items()},
        "peak": place(flare.flare_peak, flare.flare_peak)["left"],
    }


def best_page(request: Request, session: Session, detailed: bool, page: int | None = None):
    """The top flares, or a page of the whole order."""
    checked = session.scalar(select(func.count(Observation.flare_id.distinct())))
    pages = max(1, -(-checked // PAGE_SIZE))
    page = page and min(page, pages)
    first = (page - 1) * PAGE_SIZE if page else 0
    flares = best(session, first, PAGE_SIZE) if page else best(session, 0, TOP, strong=True)
    query = "detailed=1" if detailed else ""
    return templates.TemplateResponse(
        request,
        "best.html",
        {
            "rows": [ranked(flare) for flare in flares],
            "first": first,
            "detailed": detailed,
            "page": page,
            "pages": pages,
            "query": query,
            "hidden": parse_qsl(query),
            "top": TOP,
            "checked": checked,
            "total": session.scalar(select(func.count()).select_from(Flare)),
        },
    )


@app.get("/best", response_class=HTMLResponse, include_in_schema=False)
def best_top(request: Request, session: Db, detailed: bool = False):
    return best_page(request, session, detailed)


@app.get("/best/all", response_class=HTMLResponse, include_in_schema=False)
def best_all(request: Request, session: Db, detailed: bool = False, page: PageNumber = 1):
    return best_page(request, session, detailed, page)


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
    images = {}
    for code, instrument in INSTRUMENTS.items():
        periods = sorted((w for w in flare.windows if w.instrument == code), key=lambda w: w.start)
        if instrument.spec.snapshots and periods:
            images[code] = (periods, *closest_to_peak(periods, flare.flare_peak))
    times = (flare.flare_start, flare.flare_peak, flare.flare_end)
    stix_run = runs(session).get("STIX list")  # the last day that unknowns were checked against
    try:
        came_from = urlsplit(request.headers.get("referer", ""))
    except ValueError:  # not a real address
        came_from = urlsplit("")
    back = came_from.path if came_from.path in ("/best", "/best/all") else "/"
    return templates.TemplateResponse(
        request,
        "flare.html",
        {
            "flare": flare,
            "results": flare.results,
            "bars": bars,
            "images": images,
            "whole": place(flare.flare_start, flare.flare_end or flare.flare_peak),
            "marks": [place(t) for t in times if t],
            "back": back,
            "search": came_from.query if came_from.path == back else "",
            # The list's last day is the day before the stored one, which is the day after it.
            "list_last_day": stix_run and (stix_run.last_success - timedelta(days=1)),
            "after_list": bool(stix_run) and flare.flare_peak >= stix_run.last_success,
        },
        # The way back is different for each visitor, so a proxy must not share the page.
        headers={"Cache-Control": "private, no-cache"},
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

    async def lines():
        rows = csv_lines(sessions, search)
        while (text := await to_thread.run_sync(next, rows, None, limiter=csv_threads)) is not None:
            yield text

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
    responses={
        429: {"description": "Too many new flares this hour. Try again after Retry-After seconds"},
        503: {"description": "Too many downloads. Try again after Retry-After seconds"},
    },
    tags=["data"],
)
def api_light_curve(request: Request, session: Db, flare_id: int):
    """X-ray and extreme-ultraviolet measurements. The first request for a flare is slow."""
    flare = get_flare(session, flare_id)
    data = light_curves.stored(session, flare)
    if data is None:
        if not downloads.acquire(blocking=False):
            raise HTTPException(503, "Busy with other downloads", {"Retry-After": "5"})
        try:
            if over_limit(request.client.host):
                raise HTTPException(429, "Too many new flares this hour", {"Retry-After": "3600"})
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
            # The full message can name files and addresses, so it stays in the database and log.
            "error": "latest update failed" if getattr(done.get(code), "error", None) else None,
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


@app.get("/health/backfill", include_in_schema=False)
def backfill_health(request: Request, session: Db):
    """For an uptime check on the local network: fails if the latest backfill left gaps."""
    # Caddy adds this header for every visitor, so only direct local requests get an answer.
    proxied = "X-Forwarded-For" in request.headers
    if proxied or ip_address(request.client.host).is_global:
        raise HTTPException(404)
    run = runs(session).get("BACKFILL")
    if run and run.error:
        raise HTTPException(503, f"{run.error}. Start the backfill again to fill the gaps")
    return {"status": "ok" if run else "never run"}
