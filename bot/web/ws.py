"""WS /ws: forwards every EventHub message as {type, data} to a logged-in browser (spec 6.10)."""
from __future__ import annotations

import asyncio
import logging
import time

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from bot.auth import COOKIE_NAME, _netloc, user_for_token

log = logging.getLogger(__name__)

CLOSE_UNAUTHORIZED = 4401
CLOSE_BAD_ORIGIN = 4403

router = APIRouter()


def _authorized(ws: WebSocket) -> bool:
    with ws.app.state.session_factory() as s:
        return user_for_token(s, ws.cookies.get(COOKIE_NAME), int(time.time())) is not None


def _status(ws: WebSocket) -> dict:
    runner = ws.app.state.runner
    try:
        return runner.health() if runner is not None else {"status": "degraded", "loops_ok": False}
    except Exception:
        log.exception("ws status failed")
        return {"status": "degraded"}


async def _pump(ws: WebSocket, queue: asyncio.Queue, scope: anyio.CancelScope) -> None:
    try:
        while True:
            await ws.send_json(await queue.get())
    except Exception as e:  # client gone mid-send
        log.debug("ws send stopped: %s", type(e).__name__)
    scope.cancel()


async def _until_disconnect(ws: WebSocket) -> None:
    """Read (and ignore) client frames until it disconnects."""
    while (await ws.receive())["type"] != "websocket.disconnect":
        pass


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()  # accept first so the browser sees the close code
    origin = ws.headers.get("origin")
    if origin is not None and _netloc(origin) != ws.url.netloc.lower():
        await ws.close(CLOSE_BAD_ORIGIN)
        return
    if not _authorized(ws):
        await ws.close(CLOSE_UNAUTHORIZED)
        return
    hub = ws.app.state.hub
    queue = hub.subscribe()
    try:
        await ws.send_json({"type": "status", "data": _status(ws)})
        async with anyio.create_task_group() as tg:
            tg.start_soon(_pump, ws, queue, tg.cancel_scope)
            await _until_disconnect(ws)
            tg.cancel_scope.cancel()
    except WebSocketDisconnect:
        pass
    finally:
        hub.unsubscribe(queue)
