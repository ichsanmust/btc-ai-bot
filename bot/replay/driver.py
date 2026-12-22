"""Driver replay satu jendela: AIRunner, T1Baseline, dan dua PaperBroker asli dengan jam buatan.

Semua waktu di sini ada di ruang tersamar (Series sudah digeser `mask.time_shift`). Urutan per candle 5m
meniru BotRunner live: tick (AI lalu T1), lalu di batas candle (+5 detik jeda loop) funding, jam tutup
(refresh ATR + AI), 4h tutup (T1), 5m tutup (AI), dan 15m tutup (jalur breakout). Waktu berpikir AI
dianggap nol: setiap keputusan ditunggu sampai selesai sebelum tick berikutnya.
"""
from __future__ import annotations

import bisect
import logging
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import event

from bot.ai.agents import EntryAgent, PositionManager
from bot.broker import ACTIVE, FeeConfig, PaperBroker
from bot.db import Base, make_engine, make_session_factory, seed_defaults
from bot.engine.ai_runner import AIRunner
from bot.engine.breakout import N_15M, STEP_15M
from bot.engine.runner import N_4H, N_5M, N_ATR
from bot.engine.t1_baseline import T1Baseline
from bot.events import EventHub
from bot.market.types import Candle
from bot.models import Trade
from bot.notifier import Notifier
from bot.performance import resolve_counterfactuals
from bot.replay.data import Mask, Series, minute_candles, tick_path
from bot.replay.llm import ReplayStop
from bot.replay.market import ReplayMarketView
from bot.settings_store import get_state, save_settings, set_state

log = logging.getLogger(__name__)

H = 3600
STEP_5M = 300
LOOP_DELAY = 5  # BotRunner._every menjalankan langkah berwaktu 5 detik setelah batas
FUNDING_KEY = "funding_settled_ts"


@dataclass
class WindowResult:
    """Hasil satu jendela. `started_ts`/`ended_ts` dalam waktu tersamar (seperti isi database)."""
    name: str
    db_path: Path
    calls: int
    prompt_tokens: int
    completion_tokens: int
    stopped: str | None
    started_ts: int
    ended_ts: int
    open_at_stop: dict[str, int]  # trade OPEN/PENDING per akun saat loop berhenti (metrik: mark to market)


class _LimitWatch:
    """Meneruskan panggilan LLM dan mencatat bila ReplayStop terjadi (batas panggilan, LLM tidak tersedia).
    Keputusan darurat/re-entry berjalan sebagai task latar di AIRunner yang menelan exception; tanda ini
    membuat penghentian tetap terlihat."""

    def __init__(self, inner):
        self.inner = inner
        self.hit: ReplayStop | None = None

    async def chat(self, model: str, system: str, user: str):
        try:
            return await self.inner.chat(model, system, user)
        except ReplayStop as e:
            self.hit = e
            raise


def _fast_sqlite(dbapi_conn, _record) -> None:
    """Database replay sekali pakai: WAL tanpa fsync per commit (commit per tick jadi murah)."""
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=OFF")
    cur.close()


class _Replay:
    def __init__(self, start: int, end: int, cap: int, series: Series, sf, llm: _LimitWatch, env):
        self.start, self.end, self.cap = start, end, cap
        self.series = series
        self.sf = sf
        self.watch = llm
        self.fees = FeeConfig(env.taker_fee_pct, env.maker_fee_pct, env.slippage_pct)
        self.ai_broker = PaperBroker("AI", sf, self.fees)
        self.t1_broker = PaperBroker("T1", sf, self.fees)
        notifier, hub = Notifier("", ""), EventHub()  # tanpa token: send() langsung return
        self.market = ReplayMarketView(series, env.mmr_fallback)
        self.ai = AIRunner(sf, self.ai_broker, EntryAgent(llm, sf), PositionManager(llm, sf), notifier, hub,
                           self.market, env)
        self.t1 = T1Baseline(sf, self.t1_broker, notifier, hub, lambda: self.market.mmr, env)
        self.closing = False  # True sejak jam buatan mencapai `end`: tanpa entry baru (AI dan T1)
        self.clock = start
        self._times5 = [c.time for c in series.c5m]
        self._funding_ts = [t for t, _ in series.funding]

    # ---- langkah --------------------------------------------------------------------------
    async def _drain(self) -> None:
        await self.ai.drain()
        if self.watch.hit is not None:
            raise self.watch.hit

    def _close_window(self, now: int) -> None:
        with self.sf() as s:
            save_settings(s, {"bot_enabled": False})
        self.t1.on_4h_close([], now)  # kanal kosong = lepas arm T1 (tidak ada entry T1 baru)
        self.closing = True

    async def _tick(self, ts: int, price: float) -> None:
        if ts >= self.end and not self.closing:
            self._close_window(ts)
        self.clock = ts
        self.market.price = price
        await self.ai.on_tick(price, ts)
        await self._drain()
        await self.t1.on_tick(price, ts)

    def _funding(self, b: int, price: float, now: int) -> None:
        """Settle terakhir <= b, sekali per settle (bot_state seperti _funding_step). Posisi yang terisi
        setelah settle tidak membayar settle itu (batas 5m membuat jedanya hingga 5 menit, live < 1 menit)."""
        i = bisect.bisect_right(self._funding_ts, b)
        if i == 0:
            return
        settle, rate = self.series.funding[i - 1]
        if settle < self.start:
            return
        with self.sf() as s:
            if settle <= (get_state(s, FUNDING_KEY) or 0):
                return
            for broker in (self.ai_broker, self.t1_broker):
                t = broker.active_trade()
                if t is not None and t.status == "OPEN" and t.filled_ts <= settle:
                    broker.apply_funding(rate, price, now)
            set_state(s, FUNDING_KEY, settle)

    async def _boundary(self, b: int, price: float) -> None:
        now = b + LOOP_DELAY
        self.clock = now
        self._funding(b, price, now)
        if b % H == 0:
            self.market.refresh_atr(now)
            await self.ai.on_hour_close(now, price)
        if b % (4 * H) == 0 and not self.closing:
            self.t1.on_4h_close(self.market.closed("4h", now, N_4H), now)
        await self.ai.on_5m_close(self.market.closed("5m", now, N_5M), now, price)
        # terakhir, seperti live (+8 detik): lonjakan tidak memicu PM untuk posisi yang baru dibukanya
        if b % STEP_15M == 0:
            await self.ai.on_15m_close(self.market.closed("15m", now, N_15M), self.market.closed("1h", now, N_ATR),
                                       now, price)
        await self._drain()

    def _flat(self) -> bool:
        return self.ai_broker.active_trade() is None and self.t1_broker.active_trade() is None

    # ---- loop -----------------------------------------------------------------------------
    async def run(self) -> str | None:
        """Jalankan sampai jendela selesai dan posisi tutup (atau batas waktu). Kembalikan alasan berhenti."""
        # seperti BotRunner.start(): ATR dan arm T1 disiapkan sebelum tick pertama
        self.market.refresh_atr(self.start)
        self.t1.on_4h_close(self.market.closed("4h", self.start, N_4H), self.start)
        pending: tuple[int, float] | None = None  # (batas b, close candle yang berakhir di b)
        try:
            for c in self.series.c5m[bisect.bisect_left(self._times5, self.start):]:
                ticks = tick_path(c)
                # Batas b dijalankan pada b+5: setelah tick pertama candle berikutnya (ts=b) agar jam
                # tidak mundur. Bila ada celah data, batasnya jatuh sebelum candle ini.
                if pending is not None and pending[0] + LOOP_DELAY <= ticks[0][0]:
                    log.warning("celah data 5m: %d -> %d, batas di antaranya dilewati", pending[0], c.time)
                    if await self._step_boundary(pending):
                        break
                    pending = None
                await self._tick(*ticks[0])
                if pending is not None and await self._step_boundary(pending):
                    break
                for ts, p in ticks[1:]:
                    await self._tick(ts, p)
                pending = (c.time + STEP_5M, c.close)
            else:  # data habis sebelum semua posisi tutup dan sebelum batas waktu
                if not self._flat():
                    log.warning("replay dihentikan: data habis dengan posisi masih terbuka")
                    return "data_end"
        except ReplayStop as e:
            log.warning("replay dihentikan: %s", e)
            return e.reason
        finally:
            await self.ai.drain()
        return None

    async def _step_boundary(self, pending: tuple[int, float]) -> bool:
        """Jalankan batas; True bila replay selesai (setelah end: semua posisi tutup atau batas waktu)."""
        b, price = pending
        await self._boundary(b, price)
        return b >= self.end and (self._flat() or b >= self.cap)

    def open_trades(self) -> dict[str, int]:
        with self.sf() as s:
            return {acc: s.query(Trade).filter(Trade.account == acc, Trade.status.in_(ACTIVE)).count()
                    for acc in ("AI", "T1")}

    async def resolve(self) -> None:
        """Counterfactual post-hoc: jalur 'ditahan' boleh melihat semua data yang dimuat (sampai candle 5m
        terakhir), tidak hanya sampai jam akhir replay."""
        series = self.series
        now = series.c5m[-1].time + STEP_5M if series.c5m else self.clock

        async def fetch_1m(a: int, b: int) -> list[Candle]:
            i = bisect.bisect_left(self._times5, a - a % STEP_5M)
            j = bisect.bisect_right(self._times5, b)
            return [m for c in series.c5m[i:j] for m in minute_candles(c)
                    if a <= m.time <= b and m.time + 60 <= now]

        with self.sf() as s:
            await resolve_counterfactuals(s, fetch_1m, self.fees, now)


async def run_window(window, series: Series, mask: Mask, llm, settings: dict, db_path: Path,
                     env) -> WindowResult:
    """Replay satu jendela di SQLite baru `db_path`. `llm` adalah CountingLLM; `series` sudah tersamar."""
    db_path = Path(db_path)
    if db_path.exists():
        raise FileExistsError(f"database replay sudah ada: {db_path}")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    start, end = window.start + mask.time_shift, window.end + mask.time_shift
    engine = make_engine(f"sqlite:///{db_path}")
    event.listen(engine, "connect", _fast_sqlite)
    try:
        Base.metadata.create_all(engine)
        sf = make_session_factory(engine)
        with sf() as s:
            # setting dulu, baru seed: saldo awal akun = paper_start_equity dari setting replay
            max_hold = save_settings(s, settings).max_hold_hours
            seed_defaults(s, start)
        replay = _Replay(start, end, end + max_hold * H + H, series, sf, _LimitWatch(llm), env)
        stopped = await replay.run()
        open_at_stop = replay.open_trades()
        await replay.resolve()
    finally:
        engine.dispose()
    return WindowResult(window.name, db_path, llm.calls, llm.prompt_tokens, llm.completion_tokens, stopped,
                        start, replay.clock, open_at_stop)
