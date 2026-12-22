"""Simulasi T1-LONG di banyak alt sekaligus (spec 2026-12-22 §4-5). Loop per jendela 4h; candle 5m hanya dibuka
bila ada posisi atau harga bisa menyentuh level entry. Urutan di dalam candle meniru `engine.run`: tick (keluar,
lalu entry), funding, lalu arm baru di batas 4h. Satu `SimBroker` per koin; ekuitas dihitung di tingkat portofolio."""
from __future__ import annotations

import bisect
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol

from bot.backtest.data import Bars
from bot.backtest.engine import LIQ_BUFFER_PCT, START_EQUITY, STEP, _may_touch
from bot.backtest.sim import SimBroker, SimTrade
from bot.broker import FeeConfig
from bot.engine.t1_baseline import T1_PARAMS, Arm
from bot.market.indicators import ema
from bot.market.trend import trend_4h
from bot.position_sizer import size_order
from bot.replay.data import tick_path
from bot.settings_store import BotSettings

H4 = 4 * 3600
RS_BARS = 180  # 30 hari candle 4h
ATR_N = 14
DELIST_SLIP_PCT = 1.0
MAX_GAP = 24 * 3600  # celah 4h sepanjang ini dianggap suspensi/delisting, bukan harga yang bersambung


def api_fees(rank: int, slip_mult: float = 1.0) -> FeeConfig:
    """Fee API MEXC; slippage menurut peringkat volume (mulai dari 1)."""
    return FeeConfig(taker_pct=0.08, maker_pct=0.06, slippage_pct=(0.05 if rank <= 10 else 0.10) * slip_mult)


@dataclass(frozen=True)
class AltConfig:
    name: str
    btc_filter: bool
    top_k: int | None  # None = semua koin
    max_positions: int | None  # None = tiap koin berdiri sendiri, ekuitas tetap START_EQUITY
    risk_pct: float
    fees: Callable[[int], FeeConfig]
    mmr: float = 0.01


ALT_SCAN = AltConfig("ALT-SCAN", True, 10, 3, 0.5, api_fees)
ALT_ALL = AltConfig("ALT-ALL", False, None, None, 0.5, api_fees)


class Store(Protocol):
    def bars(self, symbol: str, interval: str) -> Bars: ...
    def bars_5m(self, symbol: str, start: int, end: int) -> Bars: ...
    def funding(self, symbol: str) -> list[tuple[int, float]]: ...


@dataclass
class AltTrade:
    symbol: str
    rank: int
    trade: SimTrade


@dataclass
class AltResult:
    config: str
    start: int
    end: int
    trades: list[AltTrade]
    rejections: dict[str, int] = field(default_factory=dict)
    end_equity: float = START_EQUITY


def arms(c4h: Bars) -> list[Arm | None]:
    """Arm T1 di setiap indeks candle 4h; nilainya sama persis dengan `t1_arm(candle 0..k)`."""
    n = T1_PARAMS["channel"]
    hi, lo, cl = c4h.high, c4h.low, c4h.close
    tr = [0.0] + [max(hi[i] - lo[i], abs(hi[i] - cl[i - 1]), abs(lo[i] - cl[i - 1])) for i in range(1, len(cl))]
    out: list[Arm | None] = [None] * len(cl)
    for k in range(n, len(cl)):
        total = 0.0  # bukan sum(): urutan dan pembulatannya harus sama dengan atr_simple
        for x in tr[k - ATR_N + 1:k + 1]:
            total += x
        if total:
            out[k] = Arm(max(hi[k - n + 1:k + 1]), min(lo[k - n + 1:k + 1]), T1_PARAMS["sl_atr"] * (total / ATR_N),
                         c4h.time[k])
    return out


class _Coin:
    """Data dan keadaan satu koin."""

    def __init__(self, store: Store, symbol: str, start: int):
        self.symbol = symbol
        self.c4h = store.bars(symbol, "4h")
        self.arms = arms(self.c4h)
        self.funding = store.funding(symbol)
        self.f_ts = [t for t, _ in self.funding]
        self.f_i = bisect.bisect_right(self.f_ts, start)
        self.broker = SimBroker(FeeConfig(0.0, 0.0, 0.0), START_EQUITY)
        self.arm: Arm | None = None
        self.rank = 0
        self.open_rank = 0
        self.rs = float("-inf")
        self.margin = 0.0
        self.last: tuple[int, float] | None = None  # (akhir candle 5m terakhir, close) selama ada posisi
        self.seg: list[int] = []  # indeks awal rangkaian candle tanpa celah panjang, per indeks
        for i, t in enumerate(self.c4h.time):
            new = i > 0 and t - (self.c4h.time[i - 1] + H4) >= MAX_GAP
            self.seg.append(i if new or i == 0 else self.seg[-1])

    def closed_index(self, b: int) -> int:
        """Indeks candle 4h yang tutup tepat di `b`, atau -1 bila tidak ada."""
        k = self.c4h.last_closed(b)
        return k if k >= 0 and self.c4h.time[k] + H4 == b else -1

    def ret(self, b: int) -> float | None:
        k = self.closed_index(b)
        return self.c4h.close[k] / self.c4h.close[k - RS_BARS] - 1 if k >= 0 and k - self.seg[k] >= RS_BARS else None

    def arm_at(self, b: int) -> Arm | None:
        """Arm di `b`; sesudah suspensi panjang koin harus punya RS_BARS candle baru dulu."""
        k = self.closed_index(b)
        return None if k < 0 or (self.seg[k] > 0 and k - self.seg[k] < RS_BARS) else self.arms[k]

    def suspended(self, b: int) -> bool:
        """True bila tidak ada candle 4h di jendela ini dan data berhenti atau baru lanjut setelah MAX_GAP."""
        j = bisect.bisect_left(self.c4h.time, b)
        return j >= len(self.c4h.time) or (j > 0 and self.c4h.time[j] - (self.c4h.time[j - 1] + H4) >= MAX_GAP)

    def skip_funding(self, b: int) -> None:
        while self.f_i < len(self.f_ts) and self.f_ts[self.f_i] <= b:
            self.f_i += 1

    def may_reach_arm(self, b: int) -> bool:
        """Jalan pintas: False hanya bila candle 4h jendela [b, b+4h) ada dan high-nya di bawah level entry."""
        j = bisect.bisect_left(self.c4h.time, b)
        return j >= len(self.c4h.time) or self.c4h.time[j] != b or self.c4h.high[j] >= self.arm.hi


def _month_start(ts: int) -> int:
    d = datetime.fromtimestamp(ts, timezone.utc)
    return int(datetime(d.year, d.month, 1, tzinfo=timezone.utc).timestamp())


def run_alt(store: Store, universe: dict[int, list[str]], cfg: AltConfig, start: int, end: int,
            btc: str = "BTCUSDT") -> AltResult:
    """Jalankan satu varian di [start, end); `start` harus di batas 4h UTC. Posisi terbuka di `end` ditutup."""
    if start % H4 or end % H4:
        raise ValueError("start dan end harus di batas candle 4h UTC")
    res = AltResult(cfg.name, start, end, [])
    max_leverage = BotSettings().max_leverage
    coins: dict[str, _Coin] = {}
    held: dict[str, _Coin] = {}  # koin dengan posisi terbuka
    equity = START_EQUITY
    eq0, margin0 = equity, 0.0  # ekuitas dan margin terpakai di awal candle 5m, ditambah entry di candle itu

    def coin(symbol: str) -> _Coin:
        if symbol not in coins:
            coins[symbol] = _Coin(store, symbol, start)
        return coins[symbol]

    btc_coin = coin(btc)
    e20, e50 = ema(btc_coin.c4h.close, 20), ema(btc_coin.c4h.close, 50)

    def reject(reason: str) -> None:
        res.rejections[reason] = res.rejections.get(reason, 0) + 1

    def book(c: _Coin, t: SimTrade) -> None:
        nonlocal equity
        equity += t.pnl
        held.pop(c.symbol)
        res.trades.append(AltTrade(c.symbol, c.open_rank, t))

    def btc_down(b: int) -> bool:
        k = btc_coin.c4h.last_closed(b)
        return k >= 0 and trend_4h(btc_coin.c4h.close[k], e20[k], e50[k]) == "DOWN"

    def arm_coins(b: int) -> list[_Coin]:
        """Pasang arm untuk jendela [b, b+4h); mengembalikan koin ber-arm, yang terkuat dulu."""
        for c in coins.values():
            c.arm = None
        base = btc_coin.ret(b) or 0.0
        listed = []
        for i, symbol in enumerate(universe[_month_start(b)]):
            c = coin(symbol)
            c.rank = i + 1
            r = c.ret(b)
            c.rs = float("-inf") if r is None else r - base
            if r is not None or (cfg.top_k is None and c.closed_index(b) >= 0):
                listed.append(c)
        listed.sort(key=lambda c: (-c.rs, c.rank))
        down = cfg.btc_filter and btc_down(b)
        out = []
        for c in listed[:cfg.top_k]:
            if c.symbol in held:
                continue
            c.arm = c.arm_at(b)
            if c.arm is None or not c.may_reach_arm(b):
                continue
            if down:
                reject("btc_down")  # statistik: jendela 4h yang sinyalnya diblokir filter
                c.arm = None
                continue
            out.append(c)
        return out

    def enter(c: _Coin, price: float, now: int) -> None:
        nonlocal margin0
        arm, c.arm = c.arm, None
        eq = START_EQUITY if cfg.max_positions is None else eq0
        order = size_order("LONG", "MARKET", price, price - arm.risk, price + T1_PARAMS["tp_r"] * arm.risk, eq,
                           cfg.risk_pct, max_leverage, cfg.mmr, LIQ_BUFFER_PCT)
        if order is None:
            return reject("leverage_impossible")
        margin = order.qty * price / order.leverage
        if cfg.max_positions is not None and margin + margin0 > eq:
            return reject("margin_habis")
        c.broker.fees, c.open_rank, c.margin = cfg.fees(c.rank), c.rank, margin
        c.broker.open_market(order, price, now, T1_PARAMS["max_hours"], cfg.name)
        held[c.symbol] = c
        margin0 += margin

    def candle(c: _Coin, bars: Bars, i: int, free: int | None) -> bool:
        """Satu candle 5m untuk satu koin; True bila posisi baru dibuka."""
        hi, lo, b5 = bars.high[i], bars.low[i], bars.time[i] + STEP
        opened = False
        t = c.broker.active
        if (t is not None and _may_touch(t, hi, lo, b5)) or (t is None and c.arm is not None and hi >= c.arm.hi):
            for ts, price in tick_path(bars.candle(i)):
                done = c.broker.on_tick(price, ts)
                if done is not None:
                    book(c, done)
                if c.broker.active is None and c.arm is not None and price >= c.arm.hi:
                    if free is not None and free <= 0:
                        c.arm = None
                        reject("slot_penuh")
                    else:
                        enter(c, price, ts)
                        opened = c.broker.active is not None
        while c.f_i < len(c.f_ts) and c.f_ts[c.f_i] <= b5:
            t = c.broker.active
            if t is not None and t.filled_ts <= c.f_ts[c.f_i]:
                c.broker.apply_funding(c.funding[c.f_i][1], bars.close[i])
            c.f_i += 1
        if c.broker.active is not None:
            c.last = (b5, bars.close[i])
        return opened

    def delist(c: _Coin) -> None:
        c.broker.fees = FeeConfig(c.broker.fees.taker_pct, c.broker.fees.maker_pct, DELIST_SLIP_PCT)
        book(c, c.broker.close_now(c.last[1], c.last[0], "DELIST"))

    for b in range(start, end, H4):
        for c in list(held.values()):
            if c.suspended(b):
                delist(c)
        order = list(held.values()) + arm_coins(b)
        views: list[tuple[_Coin, Bars, dict[int, int]]] = []
        for c in order:
            bars = store.bars_5m(c.symbol, b, b + H4)
            if not bars.time:
                reject("data_5m_kosong_posisi" if c.symbol in held else "data_5m_kosong_sinyal")
            if c.symbol not in held:  # settlement sampai `b` bukan milik entry di jendela ini
                c.skip_funding(b)
            views.append((c, bars, {t: i for i, t in enumerate(bars.time)}))
        for t0 in sorted({t for _, bars, _ in views for t in bars.time}):
            free = None if cfg.max_positions is None else cfg.max_positions - len(held)
            eq0, margin0 = equity, sum(h.margin for h in held.values())
            # posisi terbuka dulu, lalu koin ber-arm dari yang terkuat (sort stabil)
            for c, bars, idx in sorted(views, key=lambda v: v[0].symbol not in held):
                i = idx.get(t0)
                if i is not None and candle(c, bars, i, free) and free is not None:
                    free -= 1
    for c in list(held.values()):
        if end - c.last[0] >= 3600:  # koin berhenti di jendela terakhir
            delist(c)
        else:
            book(c, c.broker.close_now(c.last[1], c.last[0]))
    res.trades.sort(key=lambda a: (a.trade.filled_ts, a.symbol))
    res.end_equity = equity
    return res
