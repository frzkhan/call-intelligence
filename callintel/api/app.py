from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from callintel import __version__, config
from callintel.api import admin, calls, events, insights_api, qa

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
        yield
        if start_insights:
            app.state.insights.stop.set()
            app.state.insights.wake.set()
        if start_scanner:
            app.state.scanner.stop.set()
        if start_worker:
            app.state.worker.shutdown()

    app = FastAPI(title="Call Intelligence", version=__version__, lifespan=lifespan)
    app.include_router(calls.router)
    app.include_router(admin.router)
    app.include_router(events.router)
    app.include_router(qa.router)
    app.include_router(insights_api.router)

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
            return FileResponse(dist / "index.html")

    return app
