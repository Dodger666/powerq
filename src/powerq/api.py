"""Read-only JSON API."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request

from powerq import __version__, queries

router = APIRouter(prefix="/api")

AtParam = Annotated[str, Query(max_length=13)]


def _ctx(request: Request) -> tuple[Any, Any, int]:
    state = request.app.state
    return state.conn, state.settings, int(state.clock())


@router.get("/live")
async def live(request: Request) -> dict:
    conn, settings, now = _ctx(request)
    return queries.live(conn, now, settings.tz)


@router.get("/energy")
async def energy(request: Request, level: queries.Level = "day", at: AtParam = "") -> dict:
    conn, settings, now = _ctx(request)
    try:
        return queries.energy(conn, level, at, now, settings.tz)
    except queries.QueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/power")
async def power(request: Request, level: queries.Level = "day", at: AtParam = "") -> dict:
    conn, settings, _ = _ctx(request)
    try:
        return queries.power(conn, level, at, settings.tz, settings.p1_poll_seconds)
    except queries.QueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/health")
async def health(request: Request) -> dict:
    conn, settings, now = _ctx(request)
    return queries.health(conn, now, settings.solar_enabled, __version__)
