from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from callintel import __version__, auth, config
from callintel.api import (
    admin,
    agents_api,
    auth_api,
    calls,
    events,
    export_api,
    insights_api,
    overview_api,
    qa,
    quality_api,
    reports_api,
    review_api,
    search_api,
)

log = logging.getLogger("callintel")


def create_app(start_worker: bool = False, start_scanner: bool = False, start_insights: bool | None = None) -> FastAPI:
    start_insights = start_worker if start_insights is None else start_insights

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_insights:
            from callintel.insight_runner import InsightRunner
            app.state.insights = InsightRunner()
            app.state.insights.start()
        if start_worker:
            from callintel.supervisor import WorkerSupervisor
            app.state.worker = WorkerSupervisor()
            app.state.worker.start()
        if start_scanner:
            from callintel.sources.scanner import SourceScanner
            app.state.scanner = SourceScanner()
            app.state.scanner.start()
        if start_worker:
            from callintel.maintenance import Maintenance
            app.state.maintenance = Maintenance()
            app.state.maintenance.start()
        yield
        if start_insights:
            app.state.insights.stop.set()
            app.state.insights.wake.set()
        if start_scanner:
            app.state.scanner.stop.set()
        if start_worker:
            app.state.maintenance.stop.set()
            app.state.worker.shutdown()

    app = FastAPI(title="Call Intelligence", version=__version__, lifespan=lifespan)

    @app.middleware("http")
    async def same_origin_writes(request: Request, call_next):
        """Refuse changes sent from another website (the session cookie would otherwise ride along)."""
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Request from another site refused."}, status_code=403)
        return await call_next(request)

    # Everything under /api needs a signed-in user, except sign-in itself and the health check.
    # Stricter checks (manager, admin, an agent's own calls) sit on the individual endpoints.
    signed_in = [Depends(auth.require_user)]
    app.include_router(auth_api.router)
    app.include_router(calls.router, dependencies=signed_in)
    app.include_router(admin.router, dependencies=signed_in)
    app.include_router(events.router, dependencies=signed_in)
    app.include_router(qa.router, dependencies=signed_in)
    app.include_router(insights_api.router, dependencies=[Depends(auth.require_manager)])
    app.include_router(agents_api.router, dependencies=signed_in)
    app.include_router(overview_api.router, dependencies=signed_in)
    app.include_router(review_api.router, dependencies=signed_in)
    app.include_router(quality_api.router, dependencies=signed_in)
    app.include_router(reports_api.router, dependencies=signed_in)
    app.include_router(search_api.router, dependencies=signed_in)
    app.include_router(export_api.router, dependencies=signed_in)

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    # Serve the built dashboard (web/dist) with SPA fallback; in dev, Vite serves it instead.
    dist = config.WEB_DIST
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            f = (dist / path).resolve()
            if path and f.is_file() and dist.resolve() in f.parents:
                return FileResponse(f)
            # The page shell must never be cached: it names the current asset bundle, and a stale copy
            # keeps showing the old interface after an upgrade. Hashed files under /assets cache normally.
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
