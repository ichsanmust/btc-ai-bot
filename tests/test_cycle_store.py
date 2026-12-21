import pytest
from sqlalchemy.exc import IntegrityError

from bot.models import MarketCandle
from sqlalchemy.pool import StaticPool

from bot.db import init_db, make_engine, make_session_factory
from tests.conftest import NOW


@pytest.fixture
def session_factory():
    # sync_interval touches the DB from worker threads (asyncio.to_thread)
    engine = make_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    init_db(engine, NOW)
    return make_session_factory(engine)

T = 1_700_000_000


def _row(interval, t=T):
    return MarketCandle(interval=interval, time=t, open=1.0, high=2.0, low=0.5, close=1.5, volume=10.0)


def test_market_candle_roundtrip(session):
    session.add_all([_row("1d"), _row("1h")])
    session.commit()
    assert session.query(MarketCandle).count() == 2
    session.add(_row("1d"))
    with pytest.raises(IntegrityError):
        session.commit()


import asyncio

from bot.cycle.source import START_TS, STEP, parse_binance
from bot.cycle.store import last_time, load, sync_interval, upsert
from bot.market.types import Candle


def test_parse_binance_ms_to_s():
    rows = [[1502928000000, "4261.48", "4485.39", "4200.74", "4285.08", "795.15", 1503014399999, "0", 0, "0", "0", "0"]]
    assert parse_binance(rows) == [Candle(1502928000, 4261.48, 4485.39, 4200.74, 4285.08, 795.15)]


def _candles(interval, start, n):
    st = STEP[interval]
    return [Candle(start + i * st, 1.0, 2.0, 0.5, 1.5, 1.0) for i in range(n)]


class FakeClient:
    def __init__(self, interval, total, start=START_TS):
        self.data = _candles(interval, start, total)
        self.calls = []

    async def fetch(self, interval, start, limit=1000):
        self.calls.append(start)
        return [c for c in self.data if c.time >= start][:limit]


def test_sync_backfills_in_chunks(session_factory):
    fc = FakeClient("1h", 2500)
    now = START_TS + 10_000 * 3600
    n = asyncio.run(sync_interval(session_factory, fc, "1h", now))
    assert n == 2500
    assert fc.calls[:3] == [START_TS, START_TS + 1000 * 3600, START_TS + 2000 * 3600]
    with session_factory() as s:
        assert last_time(s, "1h") == START_TS + 2499 * 3600


def test_sync_skips_open_candle(session_factory):
    fc = FakeClient("1d", 5)
    now = START_TS + 4 * 86400 + 100  # candle 4 is still open
    assert asyncio.run(sync_interval(session_factory, fc, "1d", now)) == 4
    with session_factory() as s:
        assert last_time(s, "1d") == START_TS + 3 * 86400


def test_sync_incremental(session_factory):
    fc = FakeClient("4h", 10)
    now = START_TS + 100 * 14400
    asyncio.run(sync_interval(session_factory, fc, "4h", now))
    fc.calls.clear()
    fc.data += _candles("4h", START_TS + 10 * 14400, 3)
    assert asyncio.run(sync_interval(session_factory, fc, "4h", now)) == 3
    assert fc.calls[0] == START_TS + 10 * 14400


def test_upsert_ignores_existing(session_factory):
    with session_factory() as s:
        assert upsert(s, "1d", _candles("1d", START_TS, 3)) == 3
        assert upsert(s, "1d", _candles("1d", START_TS + 86400, 3)) == 1


def test_load_before_and_limit(session_factory):
    with session_factory() as s:
        upsert(s, "1d", _candles("1d", START_TS, 10))
        out = load(s, "1d", before=START_TS + 8 * 86400, limit=3)
        assert [c.time for c in out] == [START_TS + i * 86400 for i in (5, 6, 7)]
        assert len(load(s, "1d", before=None, limit=100)) == 10


def test_weekly_sync_starts_on_first_monday(session_factory):
    from bot.cycle.source import WEEK_START_TS
    fc = FakeClient("1w", 3, start=WEEK_START_TS)
    asyncio.run(sync_interval(session_factory, fc, "1w", WEEK_START_TS + 10 * 604800))
    assert fc.calls[0] == WEEK_START_TS
    with session_factory() as s:
        assert load(s, "1w", None, 10)[0].time == WEEK_START_TS
