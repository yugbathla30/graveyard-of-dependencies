"""FastAPI application factory. ``uvicorn app.main:app`` from ``backend/``."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.staticfiles import StaticFiles

from app.api.v1 import api_router
from app.core.config import VERSION, Settings
from app.core.ratelimit import TokenBucket
from app.db.session import init_db, make_engine, make_session_factory
from app.services.providers.base import ProviderSet, build_providers
from app.services.providers.http import HttpClient
from app.workers.assess import PipelineContext
from app.workers.runner import JobRunner
from app.workers.scheduler import Scheduler

log = logging.getLogger("graveyard")


class _AssetFiles(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp


def _error(status: int, detail: str, headers: Optional[dict] = None) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def create_app(settings: Optional[Settings] = None, providers: Optional[ProviderSet] = None,
               start_background: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.getLogger("graveyard").setLevel(getattr(logging, str(settings.log_level).upper(), logging.INFO))
    engine = make_engine(settings.database_url)
    init_db(engine)
    session_factory = make_session_factory(engine)
    http: Optional[HttpClient] = None
    if providers is None:
        http = HttpClient(settings)
        providers = build_providers(settings, http)
    runner = JobRunner(settings, session_factory, providers)
    scheduler = Scheduler(settings, session_factory, runner)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_background:
            await runner.start()
            await scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()
            await runner.stop()
            if http is not None:
                await http.aclose()
            engine.dispose()

    app = FastAPI(title="Graveyard of Dependencies", version=VERSION, lifespan=lifespan,
                  docs_url=None if settings.api_token else "/api/docs", redoc_url=None,
                  openapi_url=None if settings.api_token else "/api/openapi.json")
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.providers = providers
    app.state.runner = runner
    app.state.scheduler = scheduler
    app.state.limiter = TokenBucket(max(1, int(settings.rate_limit_per_min)))

    @app.exception_handler(StarletteHTTPException)
    async def _http_exc(request: Request, exc: StarletteHTTPException):
        return _error(exc.status_code, str(exc.detail), getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        errs = exc.errors()
        first = errs[0] if errs else {}
        loc = ".".join(str(p) for p in first.get("loc", ()) if p not in ("body", "query", "path"))
        msg = first.get("msg", "invalid request")
        return _error(422, f"Invalid request{': ' + loc if loc else ''}: {msg}"[:300])

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s %s (%s)", request.method, request.url.path, type(exc).__name__)
        return _error(500, "Internal server error.")

    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.include_router(api_router)

    static = Path(settings.static_dir) if settings.static_dir else None
    if static is not None and static.is_dir() and (static / "index.html").is_file():
        root = static.resolve()
        if (static / "assets").is_dir():
            app.mount("/assets", _AssetFiles(directory=str(static / "assets")), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def _spa(path: str):
            if path == "api" or path.startswith("api/"):
                raise HTTPException(404, "Not found.")
            if path:
                candidate = (root / path).resolve()
                if candidate.is_file() and root in candidate.parents:
                    return FileResponse(candidate)
            return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
    return app


_app: Optional[FastAPI] = None


def __getattr__(name: str):
    """Lazy ``app`` (PEP 562): ``uvicorn app.main:app`` still works, but merely importing this
    module (tests, CLI, tooling) no longer opens or creates the database."""
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(name)
