import json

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


# ---- FeedStream (fake connect, no network) ----
import asyncio  # noqa: E402

from bot.market.feed import FeedStream  # noqa: E402
from bot.market.types import Ticker  # noqa: E402


class FakeRest:
    async def ticker(self):
        return Ticker(price=50.0, fair_price=50.0, funding_rate=0, hold_vol=0, ts=123)


class FakeWS:
    def __init__(self, msgs):
        self.msgs, self.sent = msgs, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def send(self, data):
        self.sent.append(data)

    async def recv(self):
        if self.msgs:
            return self.msgs.pop(0)
        raise ConnectionError("dropped")


class SilentWS(FakeWS):
    """Half-open socket: accepts sends, never delivers a frame."""

    def __init__(self):
        super().__init__([])

    async def recv(self):
        await asyncio.Event().wait()


def run_stream(monkeypatch, connects, stop_after):
    """Run FeedStream.run with scripted connects; returns (prices, backoffs)."""
    real_sleep = asyncio.sleep
    backoffs, prices, klines = [], [], []

    async def fake_sleep(d):
        if d not in (0.25, 15):
            backoffs.append(d)
            if len(backoffs) >= stop_after:
                raise asyncio.CancelledError
        await real_sleep(0)

    script = iter(connects)

    def fake_connect(url, **kw):
        item = next(script)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr("bot.market.feed.asyncio.sleep", fake_sleep)
    monkeypatch.setattr("bot.market.feed.websockets.connect", fake_connect)

    async def on_price(p, ts):
        prices.append((p, ts))

    async def on_kline(iv, c):
        klines.append((iv, c))

    stream = FeedStream("ws://x", FakeRest(), on_price, on_kline, poll_seconds=0.25)

    async def go():
        try:
            await stream.run()
        except asyncio.CancelledError:
            pass

    return stream, go, prices, klines, backoffs


async def test_rest_fallback_runs_during_backoff(monkeypatch):
    stream, go, prices, _, backoffs = run_stream(
        monkeypatch, [OSError("down")] * 3, stop_after=3)
    await go()
    assert backoffs == [1.0, 2.0, 4.0]
    assert (50.0, 123) in prices
    assert stream.last_tick_ts == 123 and stream.connected is False


async def test_backoff_resets_after_successful_connect(monkeypatch):
    tick = {"channel": "push.ticker", "data": {"lastPrice": 77}, "ts": 1_700_000_000_000}
    kl = {"channel": "push.kline", "data": {"interval": "Min1", "t": 60, "o": 1, "h": 1, "l": 1, "c": 1, "q": 1}}
    ws = FakeWS([json.dumps(tick), "not json", json.dumps(kl)])
    stream, go, prices, klines, backoffs = run_stream(
        monkeypatch, [OSError("x"), OSError("x"), ws, OSError("x")], stop_after=4)
    await go()
    assert backoffs == [1.0, 2.0, 1.0, 2.0]
    assert (77.0, 1_700_000_000) in prices and klines[0][0] == "Min1"
    assert json.loads(ws.sent[0])["method"] == "sub.ticker" and len(ws.sent) == 6


async def test_poll_loop_survives_callback_errors(monkeypatch):
    real_sleep = asyncio.sleep
    n = {"c": 0}

    async def on_price(p, ts):
        n["c"] += 1
        if n["c"] == 1:
            raise ValueError("boom")

    async def fast(d):
        await real_sleep(0)

    monkeypatch.setattr("bot.market.feed.asyncio.sleep", fast)
    stream = FeedStream("ws://x", FakeRest(), on_price, None, poll_seconds=0.25)
    t = asyncio.create_task(stream._poll_loop())
    for _ in range(10):
        await real_sleep(0)
    t.cancel()
    assert n["c"] >= 2


async def test_wss_connect_uses_certifi_ssl_context(monkeypatch):
    import ssl

    seen = []

    def fake_connect(url, **kw):
        seen.append((url, kw.get("ssl")))
        raise OSError("stop")

    monkeypatch.setattr("bot.market.feed.websockets.connect", fake_connect)
    for url in ("wss://contract.mexc.com/edge", "ws://x"):
        try:
            await FeedStream(url, FakeRest(), None, None)._session()
        except OSError:
            pass
    assert isinstance(seen[0][1], ssl.SSLContext) and seen[0][1].verify_mode == ssl.CERT_REQUIRED
    assert seen[1][1] is None


async def test_silent_ws_times_out_and_reconnects(monkeypatch):
    monkeypatch.setattr("bot.market.feed.RECV_TIMEOUT_S", 0.01)
    stream, go, _, _, backoffs = run_stream(monkeypatch, [SilentWS(), OSError("x")], stop_after=2)
    await asyncio.wait_for(go(), 2)
    assert backoffs == [1.0, 2.0]  # the silent session ended (timeout) -> reconnect attempted
    assert stream.connected is False


async def _poll_once(monkeypatch, stream):
    real_sleep = asyncio.sleep

    async def fast(d):
        await real_sleep(0)

    monkeypatch.setattr("bot.market.feed.asyncio.sleep", fast)
    t = asyncio.create_task(stream._poll_loop())
    for _ in range(5):
        await real_sleep(0)
    t.cancel()


async def test_poll_loop_polls_when_connected_ws_is_silent(monkeypatch):
    import time

    prices = []

    async def on_price(p, ts):
        prices.append(p)

    stream = FeedStream("ws://x", FakeRest(), on_price, None, poll_seconds=0.25)
    stream.connected = True
    stream.ws_tick_at = time.time()  # fresh WS tick -> no REST poll
    await _poll_once(monkeypatch, stream)
    assert prices == []
    stream.ws_tick_at = time.time() - 20  # connected but silent > 15s -> REST poll
    await _poll_once(monkeypatch, stream)
    assert 50.0 in prices


async def test_funding_history_pages_until_the_start():
    pages = []

    def handler(req):
        page = int(req.url.params["page_num"])
        pages.append(page)
        rows = [{"fundingRate": page / 1000, "settleTime": (1_700_000_000 - 28_800 * (2 * page - 2 + i)) * 1000}
                for i in range(2)]
        return httpx.Response(200, json={"success": True, "data": {"totalPage": 9, "resultList": rows}})

    feed = MarketFeed("https://x.test", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    got = await feed.funding_history(1_700_000_000 - 3 * 28_800, 1_700_000_000 - 1)
    assert pages == [1, 2]
    assert [(f.next_settle_ts, f.rate) for f in got] == [(1_700_000_000 - 57_600, 0.002), (1_700_000_000 - 28_800, 0.001)]
