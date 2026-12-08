"""FastAPI application: lifespan (DB, collectors, backup), API and static UI."""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from powerq import __version__, db
from powerq.api import router
from powerq.backup import backup_loop
from powerq.collector import Collector
from powerq.config import Settings

STATIC_DIR = Path(__file__).parent / "static"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}

log = logging.getLogger("powerq")


def create_app(settings: Settings | None = None, *, start_background: bool = True) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logging.basicConfig(
            level=settings.powerq_log_level,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        conn = db.connect(settings.powerq_db_path)
        app.state.conn = conn
        tasks: list[asyncio.Task] = []
        session: aiohttp.ClientSession | None = None
        try:
            if start_background:
                session = aiohttp.ClientSession()
                collector = Collector(conn, settings, session)
                collector.recompute()
                tasks.append(asyncio.create_task(collector.run_p1(), name="p1"))
                if collector.solar is not None:
                    tasks.append(asyncio.create_task(collector.run_solar(), name="solar"))
                else:
                    log.warning("FUSIONSOLAR_KK not set: solar collection disabled")
                tasks.append(asyncio.create_task(backup_loop(conn, settings), name="backup"))
                log.info("powerQuest %s started (P1 %s)", __version__, settings.p1_host)
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if session is not None:
                await session.close()
            conn.close()

    app = FastAPI(
        title="powerQuest",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.clock = time.time

    @app.middleware("http")
    async def headers(request: Request, call_next: Callable) -> Response:
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.include_router(router)
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()  # uvicorn powerq.main:app --workers 1
