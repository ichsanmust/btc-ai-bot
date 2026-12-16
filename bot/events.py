"""EventHub: in-process fan-out of live events to subscribers (browser WebSocket)."""
import asyncio

from bot.guard_text import explain_guard_reason


class EventHub:
    def __init__(self, maxsize: int = 500):
        self._maxsize = maxsize
        self._subs: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=self._maxsize)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    def publish(self, type: str, data: dict) -> None:
        """Non-blocking; a full queue drops its oldest message."""
        msg = {"type": type, "data": data}
        for q in self._subs:
            if q.full():
                q.get_nowait()
            q.put_nowait(msg)


def activity(actor: str, text: str, ts: int, level: str = "info", trade_id: int | None = None,
             guard_reason: str | None = None, guard_detail: dict | None = None) -> dict:
    out = {"actor": actor, "text": text, "ts": ts, "level": level, "trade_id": trade_id}
    if guard_reason:
        out["guard_reason"] = guard_reason
        out["guard_text"] = explain_guard_reason(guard_reason, guard_detail)
        if guard_detail:
            out["guard_detail"] = guard_detail
    return out
