import json

import httpx
import pytest

from bot.market.feed import (
    MarketFeed, MexcError, closed_only, parse_deal_message, parse_kline_message, parse_klines,
    parse_ticker_message)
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
        if d not in (0, 0.25, 15):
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
    assert json.loads(ws.sent[0])["method"] == "sub.ticker" and len(ws.sent) == 7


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


# ---- transaksi (push.deal): setiap harga yang terjadi, bukan hanya harga saat ticker datang ----
T_MS = 1_700_000_000_000


def deal_msg(*rows):
    return json.dumps({"channel": "push.deal", "symbol": "BTC_USDT", "data": [{"p": p, "v": 1, "t": t} for p, t in rows],
                       "ts": T_MS})


def tick_msg(price, t=T_MS):
    return json.dumps({"channel": "push.ticker", "data": {"lastPrice": price}, "ts": t})


async def stream_prices(monkeypatch, *msgs):
    ws = FakeWS(list(msgs))
    _, go, prices, _, _ = run_stream(monkeypatch, [ws, OSError("x")], stop_after=2)
    await go()
    return [p for p in prices if p != (50.0, 123)], ws  # tanpa harga REST palsu saat WS putus


def test_parse_deal_message_sorts_oldest_first():
    msg = json.loads(deal_msg((102, T_MS + 900), (101, T_MS + 100)))  # MEXC mengirim yang terbaru di depan
    assert parse_deal_message(msg) == [(101.0, T_MS // 1000), (102.0, T_MS // 1000)]
    same_ms = {"channel": "push.deal", "data": [{"p": 98, "t": T_MS, "i": "12"}, {"p": 100, "t": T_MS, "i": "9"}]}
    assert [p for p, _ in parse_deal_message(same_ms)] == [100.0, 98.0]  # satu order menyapu beberapa harga
    one = {"channel": "push.deal", "data": {"p": 99, "t": T_MS}}
    assert parse_deal_message(one) == [(99.0, T_MS // 1000)]


@pytest.mark.parametrize("msg", [
    [], {"channel": "push.ticker", "data": {"lastPrice": 1}}, {"channel": "rs.sub.deal", "data": "success"},
    {"channel": "push.deal", "data": "x"}, {"channel": "push.deal", "data": [None, {"p": 1}, {"t": T_MS}]}])
def test_parse_deal_message_ignores_the_rest(msg):
    assert parse_deal_message(msg) == []


async def test_stream_subscribes_to_deals(monkeypatch):
    _, ws = await stream_prices(monkeypatch, tick_msg(100))
    assert "sub.deal" in [json.loads(m)["method"] for m in ws.sent]


async def test_wick_between_tickers_is_seen(monkeypatch):
    prices, _ = await stream_prices(
        monkeypatch, tick_msg(100), deal_msg((95, T_MS + 1000)), deal_msg((99, T_MS + 2000)), tick_msg(99, T_MS + 2500))
    assert [p for p, _ in prices] == [100.0, 95.0, 99.0]


async def test_ticker_is_not_a_price_while_deals_flow(monkeypatch):
    prices, _ = await stream_prices(monkeypatch, deal_msg((95, T_MS + 1000)), tick_msg(100, T_MS + 500))
    assert prices == [(95.0, T_MS // 1000 + 1)]


async def test_ticker_takes_over_when_deals_go_silent(monkeypatch):
    monkeypatch.setattr("bot.market.feed.DEAL_SILENT_S", -1)
    prices, _ = await stream_prices(monkeypatch, deal_msg((95, T_MS)), tick_msg(100, T_MS + 6000))
    assert prices == [(95.0, T_MS // 1000), (100.0, T_MS // 1000 + 6)]


async def test_late_deal_counts_but_time_never_goes_back(monkeypatch):
    prices, _ = await stream_prices(monkeypatch, deal_msg((95, T_MS + 3000)), deal_msg((94, T_MS)))
    assert prices == [(95.0, T_MS // 1000 + 3), (94.0, T_MS // 1000 + 3)]


async def test_repeated_price_in_the_same_second_is_processed_once(monkeypatch):
    prices, _ = await stream_prices(
        monkeypatch, deal_msg((95, T_MS), (95, T_MS + 1)), deal_msg((95, T_MS + 2)), deal_msg((95, T_MS + 1000)))
    assert prices == [(95.0, T_MS // 1000), (95.0, T_MS // 1000 + 1)]


async def test_deal_at_the_old_price_counts_after_a_rest_price():
    prices = []

    async def on_price(p, ts):
        prices.append(p)

    stream = FeedStream("ws://x", FakeRest(), on_price, None)
    await stream._deals([(95.0, 10)])
    await stream._price(100.0, 11)  # REST saat WS putus
    await stream._deals([(95.0, 11)])
    assert prices == [95.0, 100.0, 95.0]


@pytest.mark.parametrize("wick, kind", [(48258.0, "TP"), (48810.0, "SL")])
async def test_wick_between_tickers_closes_the_trade(monkeypatch, session_factory, wick, kind):
    """Trade #24, 29 Des 2026: SHORT, TP 48270, low 48258 di antara dua ticker tidak tercatat."""
    from bot.broker import PaperBroker
    from tests.test_runner import FEES
    from bot.position_sizer import SizedOrder

    broker = PaperBroker("AIP", session_factory, FEES)
    now = T_MS // 1000
    broker.open(SizedOrder("SHORT", "MARKET", 49145.0, 48800.0, 48270.0, 0.03, 2, 73683.0, 10.0), "PLAN", 24, now - 60)
    closed = []

    async def on_price(price, ts):
        closed.extend(broker.on_tick(price, ts))

    ws = FakeWS([tick_msg(48423), deal_msg((48321, T_MS + 1500), (wick, T_MS + 1000)), tick_msg(48321, T_MS + 2500)])
    monkeypatch.setattr("bot.market.feed.websockets.connect", lambda url, **kw: ws)
    with pytest.raises(ConnectionError):
        await FeedStream("ws://x", FakeRest(), on_price, None)._session()
    assert [e.kind for e in closed] == [kind]


# ---- masa tanpa aliran transaksi (WS putus): dilaporkan supaya candle 1 menitnya diperiksa ----
async def test_reconnect_reports_the_unseen_stretch_before_the_new_price(monkeypatch):
    first = FakeWS([deal_msg((95, T_MS)), deal_msg((96, T_MS + 2000))])
    second = FakeWS([deal_msg((97, T_MS + 40_000)), deal_msg((98, T_MS + 90_000))])
    stream, go, prices, _, _ = run_stream(monkeypatch, [first, second, OSError("x")], stop_after=3)
    seen = []

    async def on_blind(last, now, resumed=False):
        seen.append((last, now, prices[-1][0]))

    stream._on_blind = on_blind
    monkeypatch.setattr(FakeRest, "ticker", lambda self: asyncio.Event().wait())
    await go()
    t = T_MS // 1000
    assert [x[:2] for x in seen] == [(t + 2, t + 40)]  # jeda 50 detik tanpa transaksi di sesi yang sama bukan celah
    assert seen[0][2] == 96.0


async def test_every_rest_price_waits_for_the_stretch_before_it(monkeypatch):
    ts, seen, prices = iter(range(105, 1000, 5)), [], []

    class Rest:
        async def ticker(self):
            return Ticker(price=50.0, fair_price=50.0, funding_rate=0, hold_vol=0, ts=next(ts))

    async def on_price(p, t):
        prices.append(t)

    async def on_blind(last, now, resumed=False):
        seen.append((last, now, len(prices)))

    stream = FeedStream("ws://x", Rest(), on_price, None, poll_seconds=0.25, on_blind=on_blind)
    stream.seen_ts = 100
    real_sleep = asyncio.sleep

    async def fast(d):
        await real_sleep(0)

    monkeypatch.setattr("bot.market.feed.asyncio.sleep", fast)
    task = asyncio.create_task(stream._poll_loop())
    while len(prices) < 3:
        await real_sleep(0)
    task.cancel()
    assert seen[:3] == [(100, 105, 0), (105, 110, 1), (110, 115, 2)]


def blind_stream(seen_ts):
    prices, seen = [], []

    async def on_price(p, t):
        prices.append((p, t))

    async def on_blind(last, now, resumed=False):
        seen.append((last, now))

    stream = FeedStream("ws://x", FakeRest(), on_price, None, on_blind=on_blind)
    stream.seen_ts = seen_ts
    return stream, prices, seen


async def test_ticker_without_deals_is_reported(monkeypatch):
    """Kanal transaksi mati tetapi ticker jalan: sama butanya dengan sebelum perbaikan trade #24."""
    t = T_MS // 1000
    stream, prices, seen = blind_stream(t)
    ws = FakeWS([tick_msg(100, T_MS + ms) for ms in (2000, 5000, 7000, 10_000)])
    monkeypatch.setattr("bot.market.feed.websockets.connect", lambda url, **kw: ws)
    with pytest.raises(ConnectionError):
        await stream._session()
    assert seen == [(t, t + 2), (t + 2, t + 7)] and len(prices) == 4  # sesi baru langsung, lalu tiap 5 detik


async def test_old_deals_from_a_stuck_socket_are_not_the_price_now():
    stream, prices, seen = blind_stream(100)
    await stream._deals([(95.0, 100)])
    await stream._blind(118)
    await stream._deals([(94.0, 103), (93.0, 104)])  # candle-nya sudah diperiksa lewat laporan di atas
    assert prices == [(95.0, 100)]
    await stream._deals([(96.0, 121)])
    assert prices[-1] == (96.0, 121) and seen == [(100, 118), (118, 121)]
    await stream._deals([(97.0, 150)])
    assert len(seen) == 2  # aliran sudah normal lagi


async def test_dropped_old_deals_leave_the_ticker_in_charge():
    """Jam server terlalu maju: transaksi yang dibuang tidak boleh ikut mematikan harga cadangan."""
    stream, prices, _ = blind_stream(100)
    await stream._blind(130)
    await stream._deals([(94.0, 110)])
    assert prices == [] and stream._deal_at == 0 and stream.ws_tick_at == 0


async def test_first_ticker_after_a_reconnect_reports_the_stretch_first(monkeypatch):
    t = T_MS // 1000
    stream, prices, seen = blind_stream(t)
    ws = FakeWS([tick_msg(100, T_MS + 2000), tick_msg(100, T_MS + 4000)])
    monkeypatch.setattr("bot.market.feed.websockets.connect", lambda url, **kw: ws)
    with pytest.raises(ConnectionError):
        await stream._session()
    assert seen == [(t, t + 2)] and len(prices) == 2


async def test_only_the_first_deal_reports_a_resumed_stream():
    flags = []

    async def on_blind(last, now, resumed=False):
        flags.append(resumed)

    stream, _, _ = blind_stream(100)
    stream._on_blind = on_blind
    await stream._blind(105)
    await stream._deals([(95.0, 110)])
    assert flags == [False, True]


async def test_ticker_after_a_rest_price_does_not_turn_time_back(monkeypatch):
    """Harga REST memakai jam server, ticker memakai jam MEXC."""
    t = T_MS // 1000
    stream, prices, _ = blind_stream(t)
    await stream._price(99.0, t + 1)
    ws = FakeWS([tick_msg(100, T_MS)])
    monkeypatch.setattr("bot.market.feed.websockets.connect", lambda url, **kw: ws)
    with pytest.raises(ConnectionError):
        await stream._session()
    assert prices == [(99.0, t + 1), (100.0, t + 1)]
