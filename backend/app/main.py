from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import auth, scheduler as job_scheduler
from .db import ON_VERCEL, ensure_schema
from .routers import applications as applications_router
from .routers import companies as companies_router
from .routers import dashboard as dashboard_router
from .routers import drafts as drafts_router
from .routers import gmail as gmail_router
from .routers import jobs as jobs_router

logging.getLogger("apscheduler").setLevel(logging.INFO)
_log = logging.getLogger("applier.jobs")
_log.setLevel(logging.INFO)

# Locally there's no cron, so a background scheduler calls the same tick() that
# Vercel Cron hits, once a minute. On Vercel nothing runs between requests.
_local_scheduler = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _local_scheduler
    ensure_schema()
    if not ON_VERCEL:
        from apscheduler.schedulers.background import BackgroundScheduler

        _local_scheduler = BackgroundScheduler(timezone="UTC")
        _local_scheduler.add_job(
            job_scheduler.tick,
            "interval",
            seconds=60,
            id="tick",
            max_instances=1,
            coalesce=True,
        )
        _local_scheduler.start()
    yield
    if _local_scheduler and _local_scheduler.running:
        _local_scheduler.shutdown(wait=False)


app = FastAPI(title="Applier", lifespan=lifespan)

# On Vercel the dashboard and API share an origin, so CORS only matters for the
# local Vite dev server. (A wildcard origin with credentials would let any site
# drive the API with the session cookie.)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Starlette runs the LAST-registered middleware first, so auth (below) wraps
# this one: unauthenticated requests are rejected before touching the DB.
@app.middleware("http")
async def _schema(request: Request, call_next):
    # Serverless runtimes may skip ASGI lifespan; create tables on first use.
    path = request.url.path
    if path.startswith("/api/") and path != "/api/health" and not path.startswith("/api/auth/"):
        ensure_schema()
    return await call_next(request)


@app.middleware("http")
async def _auth(request: Request, call_next):
    return await auth.auth_middleware(request, call_next)


@app.middleware("http")
async def _no_cache(request: Request, call_next):
    # API data changes constantly (drafts, sends, replies); never let a browser
    # or CDN serve a stale copy, which made "Refresh" look broken.
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(auth.router)
app.include_router(gmail_router.router)
app.include_router(companies_router.router)
app.include_router(applications_router.router)
app.include_router(drafts_router.router)
app.include_router(jobs_router.router)
app.include_router(dashboard_router.router)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.api_route("/api/cron/tick", methods=["GET", "POST"])
def cron_tick():
    """Run whatever is due (bulk-send step, reply poll, ghosting, outreach).

    Called by Vercel Cron (GET) or any external pinger with the CRON_SECRET
    bearer token. Idempotent; call it every minute for best results.
    """
    return job_scheduler.tick()


# Serve the built React dashboard (frontend/dist) when present, so a non-Vercel
# deployment needs no separate web server. On Vercel the CDN serves it instead.
# Mounted last so /api/* routes always win.
_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if not ON_VERCEL and _DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_DIST), html=True), name="dashboard")
