"""Market Feed: public MEXC futures data (REST + WebSocket). No keys, no private API."""
import asyncio
import json
import logging
import ssl
import time
from typing import Awaitable, Callable

import certifi
import httpx
import websockets

from bot.market.types import Candle, Funding, Ticker

log = logging.getLogger(__name__)

SYMBOL = "BTC_USDT"
TF = {"1m": "Min1", "5m": "Min5", "15m": "Min15", "1h": "Min60", "4h": "Hour4", "1d": "Day1"}
STEP = {"Min1": 60, "Min5": 300, "Min15": 900, "Min60": 3600, "Hour4": 14400, "Day1": 86400}
KLINE_CHUNK = 1000  # candles per request (MEXC allows up to 2000)
RETRIES = 3
FUNDING_PAGE = 100  # settlements per request, about a month
FUNDING_PAGES = 5
WS_INTERVALS = ("Min1", "Min5", "Min15", "Min60", "Hour4")
RECV_TIMEOUT_S = 30  # no frame for this long -> treat the socket as half-open and reconnect
WS_SILENT_S = 15  # no WS tick for this long -> REST poll even while "connected"
DEAL_SILENT_S = 5  # no deal for this long -> the ticker's lastPrice counts as the price again
BLIND_AFTER_S = 15  # tickers without any deal for this long: the deal channel is down, not a quiet market
BLIND_EVERY_S = 5  # how often that is reported
FEED_LATE_S = 15  # a price older than this is late: decisions wait, and an outage is not over yet
FAILED_HOLD_S = 120  # akun yang gagal memproses harga menahan perubahan SL dan order-nya paling lama segini
CLOCK_SLACK_S = 5  # REST prices carry the server clock, deals the MEXC clock


class MexcError(Exception):
    pass


def _sec(t: float) -> int:
    t = int(t)
    return t // 1000 if t > 10_000_000_000 else t


def parse_klines(data: dict) -> list[Candle]:
    cols = [data[k] for k in ("time", "open", "high", "low", "close", "vol")]
    out = [Candle(_sec(t), float(o), float(h), float(l), float(c), float(v)) for t, o, h, l, c, v in zip(*cols)]
    return sorted(out, key=lambda c: c.time)


def closed_only(candles: list[Candle], step: int, now: int) -> list[Candle]:
    return [c for c in candles if c.time + step <= now]


class StaleCandles(Exception):
    """The newest closed candle is not in MEXC's answer yet."""


def check_fresh(closed: list[Candle], step: int, now: int) -> None:
    """Raise unless `closed` ends with the candle that closed most recently."""
    if not closed or now - (closed[-1].time + step) >= step:
        raise StaleCandles(f"candle {step}s terbaru belum tersedia")


def has_holes(candles: list[Candle], step: int) -> bool:
    return any(b.time - a.time != step for a, b in zip(candles, candles[1:]))


class MarketFeed:
    def __init__(self, base_url: str, http: httpx.AsyncClient | None = None):
        self._base = base_url.rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=10)
        self.closed_cache: dict[str, tuple] = {}  # diisi runner.fetch_closed

    async def _get(self, path: str, params: dict | None = None) -> dict:
        last: Exception | None = None
        for attempt in range(RETRIES):
            try:
                r = await self._http.get(self._base + path, params=params)
                r.raise_for_status()
                body = r.json()
                if body.get("success") is not True:
                    raise MexcError(f"MEXC {path}: success != true ({body.get('code')})")
                return body["data"]
            except (httpx.HTTPError, ValueError, KeyError, MexcError) as e:
                last = e
                if attempt < RETRIES - 1:
                    await asyncio.sleep(0.5 * 2 ** attempt)
        raise MexcError(f"MEXC {path} failed: {last}") from last

    async def klines(self, interval: str, start: int, end: int) -> list[Candle]:
        step = STEP[interval]
        seen: dict[int, Candle] = {}
        s = start
        while s <= end:
            e = min(end, s + (KLINE_CHUNK - 1) * step)
            data = await self._get(f"/api/v1/contract/kline/{SYMBOL}",
                                   {"interval": interval, "start": s, "end": e})
            for c in parse_klines(data):
                seen[c.time] = c
            s = e + step
        return [seen[t] for t in sorted(seen)]

    async def ticker(self) -> Ticker:
        d = await self._get("/api/v1/contract/ticker", {"symbol": SYMBOL})
        return Ticker(price=float(d["lastPrice"]), fair_price=float(d.get("fairPrice") or d["lastPrice"]),
                      funding_rate=float(d.get("fundingRate") or 0), hold_vol=float(d.get("holdVol") or 0),
                      ts=int(time.time()))

    async def funding(self) -> Funding:
        d = await self._get(f"/api/v1/contract/funding_rate/{SYMBOL}")
        return Funding(rate=float(d["fundingRate"]), next_settle_ts=_sec(d["nextSettleTime"]))

    async def funding_history(self, start: int, end: int) -> list[Funding]:
        """Settled rates with start < settle time <= end, oldest first (next_settle_ts = when it was settled)."""
        out: list[Funding] = []
        for page in range(1, FUNDING_PAGES + 1):
            d = await self._get("/api/v1/contract/funding_rate/history",
                                {"symbol": SYMBOL, "page_num": page, "page_size": FUNDING_PAGE})
            rows = [Funding(float(r["fundingRate"]), _sec(r["settleTime"])) for r in d["resultList"]]
            out += [f for f in rows if start < f.next_settle_ts <= end]
            if not rows or min(f.next_settle_ts for f in rows) <= start or page >= int(d.get("totalPage") or 1):
                break
        return sorted(out, key=lambda f: f.next_settle_ts)

    async def maintenance_margin_rate(self) -> float:
        d = await self._get("/api/v1/contract/detail", {"symbol": SYMBOL})
        return float(d["maintenanceMarginRate"])


def parse_ticker_message(payload: dict) -> tuple[float, int] | None:
    if not isinstance(payload, dict) or payload.get("channel") != "push.ticker":
        return None
    data = payload.get("data")
    if not isinstance(data, dict) or data.get("lastPrice") is None:
        return None
    ts = payload.get("ts") or data.get("timestamp")
    return float(data["lastPrice"]), _sec(ts) if ts else int(time.time())


def parse_deal_message(payload: dict) -> list[tuple[float, int]]:
    """Every trade in the message as (price, ts), oldest first: MEXC often sends the newest one first."""
    if not isinstance(payload, dict) or payload.get("channel") != "push.deal":
        return []
    data = payload.get("data")
    rows = data if isinstance(data, list) else [data]
    rows = [d for d in rows if isinstance(d, dict) and d.get("p") is not None and d.get("t") is not None]
    return [(float(d["p"]), _sec(d["t"])) for d in sorted(rows, key=lambda d: (int(d["t"]), int(d.get("i") or 0)))]


def parse_kline_message(payload: dict) -> tuple[str, Candle] | None:
    if not isinstance(payload, dict) or payload.get("channel") != "push.kline":
        return None
    d = payload.get("data")
    if not isinstance(d, dict) or "interval" not in d or "t" not in d:
        return None
    vol = d.get("q")
    if vol is None:
        vol = d.get("vol", 0.0)
    return d["interval"], Candle(_sec(d["t"]), float(d["o"]), float(d["h"]), float(d["l"]),
                                 float(d["c"]), float(vol or 0.0))


class FeedStream:
    """Live prices come from the deal stream, so a wick between two tickers (2-4 s apart) still reaches SL and TP.
    The ticker only fills in when no deal arrives. `on_blind(last, now, resumed)` reports a stretch the deal stream
    missed (WS down): REST prices are only samples of it. `resumed`: deals are back."""

    def __init__(self, ws_url: str, rest: MarketFeed,
                 on_price: Callable[[float, int], Awaitable[None]],
                 on_kline: Callable[[str, Candle], Awaitable[None]], poll_seconds: float = 5,
                 on_blind: Callable[..., Awaitable[None]] | None = None):
        self._url, self._rest = ws_url, rest
        self._on_price, self._on_kline, self._on_blind = on_price, on_kline, on_blind
        self._poll = poll_seconds
        self.connected = False
        self.last_tick_ts = 0
        self.ws_tick_at = 0.0  # wall-clock time of the last WS price message
        self._deal_at = 0.0  # wall-clock time of the last deal message
        self._last_price: float | None = None
        self.from_rest = False  # the price being delivered carries the server clock, not MEXC's
        self.seen_ts = 0  # every deal up to here was seen, or its stretch was reported as blind
        self._blind_ts = 0  # end of the last reported stretch
        self._new_session = False  # nothing reported yet since this connection started
        self._resuming = False  # the next deal is the first one after a blind stretch

    async def _price(self, price: float, ts: int, rest: bool = False) -> None:
        self.last_tick_ts, self._last_price, self.from_rest = ts, price, rest
        await self._on_price(price, ts)

    async def _blind(self, now: int, resumed: bool = False) -> None:
        if self._on_blind is not None and self.seen_ts:
            await self._on_blind(min(self.seen_ts, now), now, resumed)
        self.seen_ts = max(self.seen_ts, now)
        self._blind_ts, self._resuming, self._new_session = now, not resumed, False

    async def _deals(self, deals: list[tuple[float, int]]) -> None:
        if self._resuming:  # a stuck socket delivers old deals first; their candles are checked already
            deals = [d for d in deals if d[1] >= self._blind_ts - CLOCK_SLACK_S]
            if not deals:
                return
            await self._blind(deals[0][1], resumed=True)
        self.ws_tick_at = self._deal_at = time.time()
        for price, ts in deals:
            ts = max(ts, self.last_tick_ts)  # a deal can arrive late; its price counts, time never goes back
            if price != self._last_price or ts != self.last_tick_ts:
                await self._price(price, ts)
        self.seen_ts = max(self.seen_ts, deals[-1][1])
        await asyncio.sleep(0)  # a burst must not starve the web and the AI tasks

    async def _poll_loop(self) -> None:
        """REST fallback: runs for the stream's lifetime, polls while the WS is down or silent."""
        while True:
            if not self.connected or time.time() - self.ws_tick_at > WS_SILENT_S:
                try:
                    t = await self._rest.ticker()
                    await self._blind(t.ts)  # before the price: decisions waiting for it must see the wick first
                    await self._price(t.price, t.ts, rest=True)
                except Exception as e:
                    log.warning("REST ticker poll failed: %s", e)
            await asyncio.sleep(self._poll)

    async def _ping_loop(self, ws) -> None:
        while True:
            await asyncio.sleep(15)
            await ws.send(json.dumps({"method": "ping"}))

    async def _session(self) -> None:
        # certifi CA bundle, like httpx: python.org builds on macOS have no system CAs for the default context
        tls = ssl.create_default_context(cafile=certifi.where()) if self._url.startswith("wss://") else None
        async with websockets.connect(self._url, ping_interval=None, ssl=tls) as ws:
            await ws.send(json.dumps({"method": "sub.ticker", "param": {"symbol": SYMBOL}}))
            await ws.send(json.dumps({"method": "sub.deal", "param": {"symbol": SYMBOL}}))
            for iv in WS_INTERVALS:
                await ws.send(json.dumps({"method": "sub.kline", "param": {"symbol": SYMBOL, "interval": iv}}))
            self.connected = self._resuming = self._new_session = True
            self._backoff = 1.0
            ping = asyncio.create_task(self._ping_loop(ws))
            try:
                while True:
                    # wait_for raises TimeoutError on a silent (half-open) socket -> run() reconnects
                    raw = await asyncio.wait_for(ws.recv(), RECV_TIMEOUT_S)
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    if deals := parse_deal_message(msg):
                        await self._deals(deals)
                    elif (t := parse_ticker_message(msg)) is not None:
                        self.ws_tick_at = time.time()
                        silent = self.ws_tick_at - self._deal_at
                        if silent > DEAL_SILENT_S:
                            if self._new_session or (silent > BLIND_AFTER_S and t[1] - self.seen_ts >= BLIND_EVERY_S):
                                await self._blind(t[1])
                            await self._price(t[0], max(t[1], self.last_tick_ts))
                    elif (k := parse_kline_message(msg)) is not None:
                        await self._on_kline(*k)
            finally:
                ping.cancel()

    async def run(self) -> None:
        self._backoff = 1.0
        poller = asyncio.create_task(self._poll_loop())
        try:
            while True:
                try:
                    await self._session()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.warning("Market Feed WS dropped: %s", e)
                finally:
                    self.connected = False
                await asyncio.sleep(self._backoff)
                self._backoff = min(self._backoff * 2, 30.0)
        finally:
            poller.cancel()
