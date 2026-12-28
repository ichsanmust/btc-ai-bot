"""EventHub: in-process fan-out of live events to subscribers (browser WebSocket)."""
import asyncio

from bot.guard_text import explain_guard_reason


PRICE_TYPES = ("tick", "kline")  # segera digantikan yang berikutnya, jadi boleh hilang


def _make_room(q: asyncio.Queue) -> None:
    """Drop the oldest price. Without one, drop everything and tell the browser to load it all again."""
    msgs = [q.get_nowait() for _ in range(q.qsize())]
    old = next((i for i, m in enumerate(msgs) if m["type"] in PRICE_TYPES), None)
    if old is None:
        msgs = [{"type": "resync", "data": None}]
    else:
        del msgs[old]
    for m in msgs:
        q.put_nowait(m)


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
        """Non-blocking; a full queue makes room first."""
        msg = {"type": type, "data": data}
        for q in self._subs:
            if q.full():
                _make_room(q)
            q.put_nowait(msg)


def activity(actor: str, text: str, ts: int, level: str = "info", trade_id: int | None = None,
             guard_reason: str | None = None, guard_detail: dict | None = None, account: str | None = None) -> dict:
    out = {"actor": actor, "text": text, "ts": ts, "level": level, "trade_id": trade_id}
    if account:
        out["account"] = account
    if guard_reason:
        out["guard_reason"] = guard_reason
        out["guard_text"] = explain_guard_reason(guard_reason, guard_detail)
        if guard_detail:
            out["guard_detail"] = guard_detail
    return out
