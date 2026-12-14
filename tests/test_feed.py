import httpx
import pytest

from bot.market.feed import (
    MarketFeed, MexcError, closed_only, parse_kline_message, parse_klines, parse_ticker_message)
from bot.market.types import Candle


def payload(times, step=60):
    n = len(times)
    return {"success": True, "data": {
        "time": times, "open": [1.0] * n, "high": [2.0] * n, "low": [0.5] * n,
        "close": [1.5] * n, "vol": [10.0] * n}}


def make_feed(handler):
    return MarketFeed("https://x.test", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_parse_klines_ms_and_sorted():
    cs = parse_klines(payload([1_700_000_120_000, 1_700_000_000_000, 1_700_000_060_000])["data"])
    assert [c.time for c in cs] == [1_700_000_000, 1_700_000_060, 1_700_000_120]
    assert [c.time for c in parse_klines(payload([1_700_000_060, 1_700_000_000])["data"])] == [1_700_000_000, 1_700_000_060]
    assert cs[0].volume == 10.0 and cs[0].high == 2.0


def test_closed_only_drops_running_candle():
    cs = [Candle(t, 1, 1, 1, 1, 1) for t in (0, 60, 120)]
    assert [c.time for c in closed_only(cs, 60, 130)] == [0, 60]
    assert [c.time for c in closed_only(cs, 60, 180)] == [0, 60, 120]


async def test_klines_chunks_long_range():
    calls = []

    def handler(req):
        s, e = int(req.url.params["start"]), int(req.url.params["end"])
        calls.append((s, e))
        assert req.url.params["interval"] == "Min1"
        return httpx.Response(200, json=payload(list(range(s, e + 1, 60))))

    feed = make_feed(handler)
    cs = await feed.klines("Min1", 0, 60 * 2500)
    assert len(calls) >= 3
    times = [c.time for c in cs]
    assert times == sorted(set(times)) and times[0] == 0 and times[-1] == 60 * 2500
    assert len(times) == 2501


async def test_ticker_and_funding_parse():
    def handler(req):
        p = req.url.path
        if p.endswith("/ticker"):
            return httpx.Response(200, json={"success": True, "data": {
                "lastPrice": 100.5, "fairPrice": 100.4, "fundingRate": 0.0001, "holdVol": 55}})
        if "funding_rate" in p:
            return httpx.Response(200, json={"success": True, "data": {
                "fundingRate": 0.0002, "nextSettleTime": 1_700_000_000_000}})
        return httpx.Response(200, json={"success": True, "data": {"maintenanceMarginRate": 0.004}})

    feed = make_feed(handler)
    t = await feed.ticker()
    assert (t.price, t.fair_price, t.funding_rate, t.hold_vol) == (100.5, 100.4, 0.0001, 55)
    f = await feed.funding()
    assert f.rate == 0.0002 and f.next_settle_ts == 1_700_000_000
    assert await feed.maintenance_margin_rate() == 0.004


async def test_error_raises_mexc_error(monkeypatch):
    async def nosleep(_):
        pass
    monkeypatch.setattr("bot.market.feed.asyncio.sleep", nosleep)
    n = {"c": 0}

    def handler(req):
        n["c"] += 1
        return httpx.Response(200, json={"success": False, "code": 510})

    with pytest.raises(MexcError):
        await make_feed(handler).ticker()
    assert n["c"] == 3

    def http_err(req):
        return httpx.Response(500)

    with pytest.raises(MexcError):
        await make_feed(http_err).funding()


def test_parse_ticker_message():
    msg = {"channel": "push.ticker", "data": {"symbol": "BTC_USDT", "lastPrice": 101.5}, "ts": 1_700_000_000_123}
    assert parse_ticker_message(msg) == (101.5, 1_700_000_000)
    assert parse_ticker_message({"channel": "pong", "data": 1}) is None
    assert parse_ticker_message({"channel": "push.ticker", "data": {}}) is None


def test_parse_kline_message():
    msg = {"channel": "push.kline", "data": {
        "interval": "Min1", "t": 1_700_000_040, "o": 1, "h": 3, "l": 0.5, "c": 2, "q": 7}}
    assert parse_kline_message(msg) == ("Min1", Candle(1_700_000_040, 1.0, 3.0, 0.5, 2.0, 7.0))
    msg["data"].pop("q")
    msg["data"]["vol"] = 9
    assert parse_kline_message(msg)[1].volume == 9.0
    assert parse_kline_message({"channel": "push.ticker", "data": {}}) is None
