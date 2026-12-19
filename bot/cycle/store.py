"""market_candles read/write and incremental sync from Binance."""
from __future__ import annotations

import asyncio

from sqlalchemy import func, select

from bot.cycle.source import LIMIT, START_TS, STEP, WEEK_START_TS
from bot.market.types import Candle
from bot.models import MarketCandle


def _candle(m: MarketCandle) -> Candle:
    return Candle(m.time, m.open, m.high, m.low, m.close, m.volume)


def upsert(s, interval: str, candles: list[Candle]) -> int:
    """Insert candles whose (interval, time) is not stored yet; returns rows added."""
    if not candles:
        return 0
    lo, hi = min(c.time for c in candles), max(c.time for c in candles)
    have = set(s.scalars(select(MarketCandle.time).where(
        MarketCandle.interval == interval, MarketCandle.time.between(lo, hi))))
    new = {c.time: c for c in candles if c.time not in have}
    s.add_all(MarketCandle(interval=interval, time=c.time, open=c.open, high=c.high, low=c.low,
                           close=c.close, volume=c.volume) for c in new.values())
    s.commit()
    return len(new)


def last_time(s, interval: str) -> int | None:
    return s.scalar(select(func.max(MarketCandle.time)).where(MarketCandle.interval == interval))


def load(s, interval: str, before: int | None, limit: int) -> list[Candle]:
    """Up to `limit` candles with time < before (all when None), ascending."""
    q = select(MarketCandle).where(MarketCandle.interval == interval)
    if before is not None:
        q = q.where(MarketCandle.time < before)
    rows = s.scalars(q.order_by(MarketCandle.time.desc()).limit(limit)).all()
    return [_candle(m) for m in reversed(rows)]


async def sync_interval(sf, client, interval: str, now: int) -> int:
    """Fetch closed candles after the last stored one (from START_TS when empty); returns rows added."""
    step = STEP[interval]

    def _last():
        with sf() as s:
            return last_time(s, interval)

    def _save(batch):
        with sf() as s:
            return upsert(s, interval, batch)

    last = await asyncio.to_thread(_last)
    first = WEEK_START_TS if interval == "1w" else START_TS
    start = first if last is None else last + step
    added = 0
    while start + step <= now:
        got = await client.fetch(interval, start, LIMIT)
        closed = [c for c in got if c.time >= start and c.time + step <= now]
        if closed:
            added += await asyncio.to_thread(_save, closed)
            start = closed[-1].time + step
        if len(got) < LIMIT or not closed:
            break
    return added
