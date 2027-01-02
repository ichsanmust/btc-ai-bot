"""BotRunner: the process-level loop driving every paper account live (market data, timers, restart
recovery, funding, feed health) plus LiveMarketView, the Market Context source for the AI accounts."""
from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import asdict, dataclass
from functools import partial

from sqlalchemy import text

from bot import env_settings, planner_versions, rules
from bot.broker import BrokerEvent, FeeConfig, PaperBroker
from bot.engine import scenario
from bot.engine.ai_runner import OWNER, AIRunner
from bot.engine.follow import FollowRunner
from bot.engine.planner import PlannerRunner
from bot.engine.scenario import CANDLE_S
from bot.engine.breakout import Breakout, breakout
from bot.engine.spike import BLOCK_S, COOLDOWN_S, N_15M, RecentSpike, recent_spike, spike_signal
from bot.engine.trigger_watcher import HOUR_CATCH_UP_S, PriceWindow
from bot.engine.t1_baseline import T1Baseline
from bot.events import EventHub, activity
from bot.exits import CLOSE_KINDS
from bot.market.context import (
    N_EMA, PLAN_15M, RANGE_15M, VOLUME_AVG_BARS, build_market_context, flow_summary, range_24h, with_15m,
)
from bot.market.feed import (
    CLOCK_SLACK_S, FAILED_HOLD_S, FEED_LATE_S, STEP, TF, FeedStream, MarketFeed, check_fresh, closed_only, has_holes)
from bot.market.flow import BinanceFlow
from bot.market.indicators import atr_simple
from bot.market.types import Candle, Funding
from bot.models import Account, EquitySnapshot, OISnapshot, PlanScenario, Trade
from bot.notifier import Notifier, fmt_closed, fmt_error, fmt_expired, fmt_filled, fmt_spike
from bot.decision_report import update_report
from bot.performance import resolve_counterfactuals
from bot.process_log import ProcessLog, trace_call
from bot.settings_store import PeriodBlocked, get_state, load_settings, put_state, set_state, start_new_period
from bot.timeutil import next_boundary

log = logging.getLogger(__name__)

H = 3600
HOLE_WINDOW = 260  # candle terbaru yang harus lengkap sebelum AI ditanya
N_4H, N_1D = 260, 30  # candles requested: >= 250 closed (T1 levels) / >= 20 closed
N_5M = 30  # volume_spike needs 21 closed 5m candles
N_PLAN_15M = 3  # candle 15m untuk konfirmasi skenario: cukup yang baru tutup
# candle 15m untuk letak entry trade yang ditutup dalam 24 jam terakhir: 72 jam lama posisi paling panjang + 24 jam + rentangnya
N_RANGE_15M = (72 + 24) * 4 + RANGE_15M
HOUR_DELAY_S = 5  # detik setelah candle 1 jam tutup
HOUR_CHECKED = "hour_check_ts"  # bot_state: pergantian jam terakhir yang selesai diperiksa
PLANNER_DELAY_S = 8  # detik setelah candle 15 menit tutup
SPIKE_WAIT_S = 15  # cek lonjakan paling lama ditunggu sebelum candle 15 menit diperiksa
N_ATR = 30  # ATR14(1h) needs 15 closed 1h candles
OI_EVERY = 300
OI_WINDOW = 4 * H
FEED_STALE_S = 60
LATE, STOPPED = "late", "stopped"
FEED_TEXT = {
    LATE: fmt_error("harga yang diproses bot telat lebih dari 1 menit\nSL dan TP tetap diperiksa berurutan, keputusan "
                    "baru menunggu harga terkini"),
    STOPPED: fmt_error("data harga putus lebih dari 1 menit"),
    None: "Data harga pulih",
}
CLOCK_WINDOW_S = H  # selisih jam dinilai dari harga selama ini
TICK_STATE_EVERY = 10
DOWN = "Terjadi saat bot mati"
GAP = "Terjadi saat data harga putus"
RETRY_S = 5  # jeda antar percobaan mengambil candle
KEEP_CANDLES_S = 60  # candle tutup yang baru diambil dipakai bersama selama ini; tidak lama, MEXC bisa merevisinya
CONTEXT_TRIES = 3  # candle untuk AI
ARM_TRIES = 20  # candle 4 jam untuk level T1
GAP_WAIT_S = 300  # harga live paling lama ditahan segini untuk memeriksa celah, lalu diproses lagi
FETCH_TIMEOUT_S = 60  # satu kali mengambil candle 1 menit
BLIND_FETCH_S = 10  # sama, saat harga REST tetap datang: harga live tidak boleh lama tertahan
BROKEN_GIVE_UP_S = H  # akun yang pemulihannya gagal terus tidak dicoba lagi untuk masa yang lebih lama dari ini
BLIND_RETRY_S = (5, 15, 30, 60)  # jeda setelah pemeriksaan itu gagal, makin lama
FUNDING_TIMEOUT_S = 15  # mengambil riwayat funding saat pemulihan
FUNDING_LOOKBACK_S = 8 * H  # jarak antar funding paling lama di MEXC
HOLE_TRIES = 3  # candle 1 menit yang bolong diminta ulang, lalu dilewati dengan peringatan
_TF_NAME = {v: k for k, v in TF.items()}
_TASK_JOB = {"AI hour close": "1h", "AI 5m close": "5m", "AI Perencana 15m": "15m"}  # tugas latar yang dimulai sebuah pekerjaan berkala


@dataclass(frozen=True)
class Job:
    """One timed job: `step` is the method run every `every` seconds, `delay` seconds after the boundary."""
    name: str
    every: int
    step: str
    delay: int
    label: str
    info: str


JOBS = (
    Job("1h", H, "_hour_step", HOUR_DELAY_S, "AI",
        "Trailing Stop digeser, lalu Position Manager menilai posisi yang terbuka atau Entry Agent mencari entry."),
    Job("4h", 4 * H, "_four_hour_step", 5, "Level T1 dan T1-LONG",
        "Batas harga masuk T1 dan T1-LONG dihitung ulang dari candle 4 jam. Tanpa AI."),
    Job("5m", 300, "_five_min_step", 5, "Cek volume",
        "Saat ada posisi AI, volume 5 menit yang melonjak memanggil Position Manager lebih cepat, bila harganya "
        "melawan posisi. Trailing stop trade ikut lonjakan juga digeser."),
    Job("15m", 900, "_planner_step", PLANNER_DELAY_S, "AI Perencana dan Lonjakan",
        "Lonjakan dan tembus volume kuat di candle 15 menit yang baru tutup langsung diikuti akun Lonjakan. Setelah itu "
        "skenario AI Perencana diperiksa, posisinya dinilai, dan rencana baru diminta tiap jam."),
    Job("spike", 900, "_spike_step", 10, "Cek lonjakan harga",
        "Mengirim notifikasi bila harga bergerak sangat cepat. Entry ikut lonjakan dikerjakan jadwal AI Perencana dan Lonjakan."),
    Job("funding", 60, "_funding_step", 1, "Funding",
        "Biaya funding dihitung ke posisi yang terbuka saat jadwalnya tiba."),
    Job("feed", 5, "_feed_step", 0, "Pantau data harga",
        "Mengirim peringatan bila harga dari MEXC berhenti lebih dari 1 menit."),
    Job("oi", OI_EVERY, "_oi_step", 5, "Open interest", "Menyimpan jumlah kontrak terbuka untuk bahan penilaian AI."),
    Job("equity", H, "_equity_step", 10, "Catat saldo", "Menyimpan saldo semua akun untuk grafik performa."),
    Job("counterfactual", H, "_counterfactual_step", 60, "Banding tanpa Position Manager",
        "Menghitung hasil trade seandainya Position Manager tidak mengubahnya."),
    Job("report", H, "_report_step", 150, "Rapor keputusan",
        "Menilai skenario AI Perencana yang tidak jadi, pembanding tanpa AI, serta rally dan crash. Tidak membuka posisi."),
)
QUIET_JOB_S = 900  # pekerjaan yang lebih sering dari ini masuk daftar kejadian hanya bila gagal
IDLE = object()  # hasil langkah yang memang tidak punya pekerjaan: tidak masuk daftar kejadian
PENDING = object()  # hasil langkah yang meneruskan kerjanya ke tugas latar: dicatat saat tugas itu selesai


def _now() -> int:
    return int(time.time())


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


class CandleHoles(Exception):
    """Some 1m candles of the replayed range are missing."""


def _replayable(broker: PaperBroker, c: Candle) -> Candle | None:
    """The part of a 1m candle that may touch the active trade as it is now. None: it ended before the trade's
    last change (fill, SL move, ...). Only its close when the change fell inside it: high and low may be older."""
    changed = broker.changed_ts()
    if c.time + 60 <= changed:
        return None
    return Candle(c.time, c.close, c.close, c.close, c.close, c.volume) if c.time < changed else c


def _kept(feed: MarketFeed, interval: str, n: int, now: int) -> list[Candle] | None:
    """At least n closed candles asked moments ago, when they still end with the newest one. At the turn of an hour
    several jobs want the same candles within seconds."""
    hit = getattr(feed, "closed_cache", {}).get(interval)
    if hit is None:
        return None
    at, had, closed = hit
    step = STEP[interval]
    if had < n or not 0 <= _now() - at < KEEP_CANDLES_S or closed[-1].time != now // step * step - step:
        return None
    return closed[-n:]


def _keep(feed: MarketFeed, interval: str, n: int, closed: list[Candle]) -> None:
    """Only complete answers. A longer one is not replaced by a shorter one that ends at the same candle."""
    cache = getattr(feed, "closed_cache", None)
    if cache is None:
        return
    hit = cache.get(interval)
    if hit is None or n >= hit[1] or closed[-1].time != hit[2][-1].time or _now() - hit[0] >= KEEP_CANDLES_S:
        cache[interval] = (_now(), n, closed)


async def fetch_closed(feed: MarketFeed, interval: str, n: int, now: int, tries: int,
                       holes_ok: bool = False) -> list[Candle]:
    """The last n closed candles, asked again while MEXC fails or the newest one is missing. A hole further
    back is asked again too (not with `holes_ok`), but accepted on the last try: MEXC may simply not have that candle."""
    step = STEP[interval]
    got = _kept(feed, interval, n, now)
    if got is not None:
        return got
    for left in range(tries - 1, -1, -1):
        try:
            closed = closed_only(await feed.klines(interval, now - n * step, now), step, now)
            check_fresh(closed, step, now)
        except Exception:
            if left == 0:
                raise
        else:
            holes = has_holes(closed[-HOLE_WINDOW:], step)  # lubang yang lebih tua nyaris tidak menggeser EMA
            if not holes:
                _keep(feed, interval, n, closed)
            if holes_ok or not holes:
                return closed
            if left == 0:
                log.warning("%s candles have holes", interval)
                return closed
        await _sleep(RETRY_S)
    raise AssertionError("tries must be >= 1")


class LiveMarketView:
    """MarketView over the live Market Feed: closed candles only; ATR14(1h) cached from the last fetch."""

    def __init__(self, feed: MarketFeed, session_factory, flow: BinanceFlow | None = None):
        self.feed = feed
        self.flow = flow  # delta Binance untuk AI Perencana, opsional
        self.session_factory = session_factory
        self.mmr = math.nan  # set by BotRunner
        self._atr = math.nan
        self._atr_ts = 0  # candle 1h terbaru di balik ATR itu
        self._c15: list[Candle] = []  # dari load_range terakhir
        self._spike: RecentSpike | None = None  # lonjakan terbaru yang diketahui load_spike
        self._breakout: Breakout | None = None  # tembus rentang 24 jam terbaru yang diketahui load_spike

    async def _closed(self, interval: str, n: int, now: int) -> list[Candle]:
        step = STEP[interval]
        got = _kept(self.feed, interval, n, now)
        return closed_only(await self.feed.klines(interval, now - n * step, now), step, now) if got is None else got

    def _cache_atr(self, c1h: list[Candle]) -> None:
        """Two accounts fetch at the same time: an answer from before the hour turned must not undo a newer ATR."""
        if c1h and c1h[-1].time < self._atr_ts:
            return
        self._atr_ts = c1h[-1].time if c1h else 0
        atr = atr_simple(c1h, 14)
        self._atr = atr[-1] if atr and atr[-1] is not None else math.nan

    async def refresh_atr(self, now: int, tries: int = CONTEXT_TRIES) -> None:
        """Refresh the cached ATR14(1h) from closed 1h candles (no full context fetch). Without the newest candle the
        ATR known so far stays; with none known yet, the older candles will do."""
        try:
            c1h = await fetch_closed(self.feed, "Min60", N_ATR, now, tries)
        except Exception:
            if not math.isnan(self._atr):
                raise
            c1h = await self._closed("Min60", N_ATR, now)
        self._cache_atr(c1h)

    async def context(self, now: int) -> dict:
        return (await self._context(now))[0]

    async def _context(self, now: int) -> tuple[dict, list[Candle], list[Candle]]:
        """Market Context and the 1h and 4h candles behind it."""
        c1h = await fetch_closed(self.feed, "Min60", N_EMA, now, CONTEXT_TRIES)
        c4h = await fetch_closed(self.feed, "Hour4", N_EMA, now, CONTEXT_TRIES)
        c1d = await fetch_closed(self.feed, "Day1", N_1D, now, CONTEXT_TRIES)
        ticker = await self.feed.ticker()
        funding = await self.feed.funding()
        with self.session_factory() as s:
            # 4 hours back plus one snapshot interval, so the 4h OI change has a base point.
            rows = (s.query(OISnapshot).filter(OISnapshot.ts >= now - OI_WINDOW - OI_EVERY + 1)
                    .order_by(OISnapshot.ts).all())
            oi = [(r.ts, r.hold_vol) for r in rows]
        self._cache_atr(c1h)
        return build_market_context(c1h, c4h, c1d, ticker.price, now, funding, oi), c1h, c4h

    async def plan_context(self, now: int) -> dict:
        """The same context plus closed 15m candles and the flow summary, for the AI Perencana account."""
        (context, c1h, c4h), delta = await asyncio.gather(self._context(now), self._delta(now))
        c15 = await fetch_closed(self.feed, "Min15", VOLUME_AVG_BARS + 1, now, CONTEXT_TRIES, holes_ok=True)
        if has_holes(c15[-PLAN_15M:], CANDLE_S):  # yang dibaca AI satu per satu ditunggu sampai lengkap
            c15 = await fetch_closed(self.feed, "Min15", PLAN_15M + 1, now, CONTEXT_TRIES)
        return with_15m(context, c15) | {"flow": flow_summary(c15, c1h, c4h, delta)}

    async def _delta(self, now: int) -> dict | None:
        return await self.flow.delta_pct(now) if self.flow is not None else None

    async def load_range(self, now: int) -> None:
        """Candles for range_24h. Asked once: a plan goes on without the range when MEXC does not have them."""
        try:
            self._c15 = await fetch_closed(self.feed, "Min15", N_RANGE_15M + 1, now, 1)
        except Exception as e:
            log.warning("no candles for the 24h range: %s", e)

    def range_24h(self, ts: int, price: float) -> dict | None:
        """Where `price` was in the 24 hours before `ts`, from the candles of the last load_range."""
        return range_24h(self._c15, price, ts)

    async def load_spike(self, now: int) -> None:
        """Look for a spike in the last hours and a breakout at the last close. The one already known stays when the
        candles are missing or incomplete.
        The 1h candles are asked once, without waiting for the newest: the ATR leaves the last hour out anyway, and an
        entry may be waiting for this."""
        try:
            c15, c1h = await asyncio.gather(
                fetch_closed(self.feed, "Min15", VOLUME_AVG_BARS + 1, now, CONTEXT_TRIES, holes_ok=True),
                self._closed("Min60", N_ATR + BLOCK_S // H, now))
            self._breakout = breakout(c15, c1h, now) or self._breakout
            c15 = c15[-(N_15M + BLOCK_S // CANDLE_S + 1):]
            found = recent_spike(c15, c1h, now)
        except Exception as e:
            log.warning("spike check failed: %s", e)
            return
        if has_holes(c15, CANDLE_S):
            log.warning("candle 15m berlubang, lonjakan tidak bisa dicek dengan lengkap")
        if found is not None and (self._spike is None or found.ts >= self._spike.ts):
            self._spike = found

    def spike(self, now: int) -> RecentSpike | None:
        """The newest spike whose direction AI Perencana may not trade against at `now`."""
        return self._spike if self._spike is not None and now - self._spike.ts < BLOCK_S else None

    def breakout(self, now: int) -> Breakout | None:
        """The close outside the 24h range of the 15m candle that closed last at `now`."""
        b = self._breakout
        return b if b is not None and b.ts == now // CANDLE_S * CANDLE_S else None

    def atr1h(self) -> float:
        return self._atr


class BotRunner:
    def __init__(self, env, session_factory, feed: MarketFeed, market: LiveMarketView, ai: AIRunner,
                 t1: T1Baseline, ai_broker: PaperBroker, t1_broker: PaperBroker, notifier: Notifier,
                 hub: EventHub, t1l: T1Baseline | None = None, t1l_broker: PaperBroker | None = None,
                 trace: ProcessLog | None = None, planner: PlannerRunner | None = None,
                 planner_broker: PaperBroker | None = None, follow: FollowRunner | None = None,
                 follow_broker: PaperBroker | None = None):
        self.env = env
        self.session_factory = session_factory
        self.feed = feed
        self.market = market
        self.ai = ai
        self.t1 = t1
        self.ai_broker = ai_broker
        self.t1_broker = t1_broker
        self.t1l = t1l  # T1-LONG (akun T1L), opsional
        self.t1l_broker = t1l_broker
        self.planner = planner  # AI Perencana (akun AIP), opsional
        self.planner_broker = planner_broker
        self.follow = follow  # Lonjakan (akun SPK), opsional
        self.failed_15m: set[str] = set()  # akun yang gagal di cek 15 menit terakhir; kosong: gagal sebelum sampai ke akun
        self.follow_broker = follow_broker
        self.notifier = notifier
        self.hub = hub
        self.trace = trace if trace is not None else ProcessLog()
        for eng in self._t1_engines():
            eng.trace = self.trace
        self.market.mmr = env.mmr_fallback
        self.stream = FeedStream(env.mexc_ws_url, feed, self.on_price, self.on_kline, on_blind=self.on_blind)
        self.price: float | None = None
        self.started_at: int | None = None
        self.loops_ok = False
        self.drain_timeout = 10.0
        self._loops: list[asyncio.Task] = []
        self._tasks: set[asyncio.Task] = set()  # background AI decisions (hour / 5m close)
        self._funding: Funding | None = None
        self._feed: str | None = None  # gangguan yang sudah dikabarkan: LATE atau STOPPED
        self._cpu = (time.monotonic(), time.process_time())
        self._lag = 0  # umur harga terakhir saat tiba, detik, di luar selisih jam
        self._lags = PriceWindow(CLOCK_WINDOW_S)  # umur harga saat tiba; yang terkecil = selisih jam server dan MEXC
        self._late_since: int | None = None  # jam server sejak harga telat
        self._late_worst = 0  # telat terbesar selama itu
        self._late_shown = False  # telat yang terakhir dikirim ke halaman web
        self._state_ts = 0
        self._price_ts = 0  # harga terakhir yang sudah diproses broker
        self._price_at = 0  # jam server saat harga itu diproses (jam MEXC bisa berbeda)
        self._gap_task: asyncio.Task | None = None  # celah harga sedang diperiksa
        self._blind_from: int | None = None  # sejak ini aliran transaksi putus dan candle 1 menitnya belum diperiksa
        self._blind_to = 0
        self._blind_next = 0  # percobaan berikutnya paling cepat (jam server)
        self._failed_from: dict[str, int] = {}  # per akun: harga gagal diproses sejak ini dan candle-nya belum diperiksa
        self._failing: set[str] = set()  # akun yang harga terakhirnya gagal diproses
        self._hold_until: dict[str, int] = {}  # sampai kapan (jam server) langkah akun itu menunggu pemeriksaannya
        self._hold_end: dict[str, int] = {}  # batas kerasnya, supaya gagal yang putus-nyambung tidak menahan terus
        self._broken: set[str] = set()  # akun yang gagal di pemulihan terakhir
        self._broken_fails = 0
        self._broken_told: set[str] = set()  # akun yang gagal dipulihkan dan sudah dikabarkan
        self._tick_fails = 0  # pemeriksaan yang dijadwalkan sejak harga gagal diproses sebuah akun
        self._blind_fails = self._blind_holes = 0
        self._blind_since: int | None = None  # gagal sejak
        self._blind_told = self._blind_run = False
        self._held: list[tuple[float, int]] = []  # harga yang datang selama itu
        self._waiters: list[tuple[str | None, asyncio.Future]] = []  # langkah yang menunggu harga live berikutnya
        for account, eng in self.ai_engines().items():
            eng.wait_price, eng.price_late = partial(self.wait_price, account), self._late
        self._pub_ts = 0
        self._stopping = False
        self._stop_in_gap = False

    def apply_env_settings(self, changes: dict) -> None:
        """Pakai perubahan dari halaman Setting tanpa restart. Kunci di env_settings.RESTART menunggu start berikutnya."""
        env = self.env
        for key, value in changes.items():
            if key not in env_settings.RESTART:
                setattr(env, key, value)
        for broker in self._brokers():
            broker.fees = FeeConfig(env.taker_fee_pct, env.maker_fee_pct, env.slippage_pct)
        self.notifier.configure(env.telegram_bot_token, env.telegram_chat_id)

    # ---- lifecycle -------------------------------------------------------
    async def start(self) -> None:
        now = _now()
        self.started_at = now
        try:
            self.market.mmr = await self.feed.maintenance_margin_rate()
        except Exception as e:
            log.warning("MMR unavailable, fallback %.4f: %s", self.env.mmr_fallback, e)
        try:
            await self.market.refresh_atr(now, tries=1)
        except Exception:
            log.exception("ATR warm-up failed")
        try:  # sebelum pemulihan, supaya funding yang jatuh sesaat setelah start tidak terlewat
            self._funding = await asyncio.wait_for(self.feed.funding(), FUNDING_TIMEOUT_S)
        except Exception as e:
            log.warning("funding schedule unavailable at start: %s: %s", type(e).__name__, e)
        if self.planner is not None:
            try:
                self.planner.restore_scenarios()
            except Exception:
                log.exception("restoring scenarios failed")
                self._drop_scenarios("bot dimulai ulang")
        try:
            await self.recover(now, strict=True, holes_ok=False)
            self._price_ts = self._price_at = now
        except Exception:
            log.exception("recovery failed")
            await self.notifier.send(fmt_error("pemulihan candle 1m gagal, dicoba lagi"))
            self._start_gap(None, DOWN)
        if self._gap_task is None:
            try:
                await self._four_hour_step(now, tries=1, wait=False)
            except Exception:
                log.exception("initial T1 arm failed")
                self._spawn(self._four_hour_step(now), "4h")
        else:  # level T1 baru menunggu celahnya diperiksa dengan level lama
            self._spawn(self._four_hour_step(now), "4h")
        self.sync_rules(now)
        self.stream.seen_ts = now
        self._loops = [asyncio.create_task(self.stream.run())]
        self._loops += [asyncio.create_task(self._every(j.name, j.every, getattr(self, j.step), j.delay)) for j in JOBS]
        for task in self._loops:
            task.add_done_callback(self._loop_done)
        self.loops_ok = True
        self._spawn(self._catch_up_hour(_now()), "1h catch-up")
        if self.planner is not None or self.follow is not None:
            self._spawn(self._catch_up_15m(_now()), "15m catch-up")  # waktu loop dijadwalkan, bukan awal start

    def sync_rules(self, now: int | None = None) -> None:
        """Catat perubahan aturan (start, dan setelah Setting atau koneksi AI disimpan). Panggil di event loop."""
        now = _now() if now is None else now
        try:
            with self.session_factory() as s:
                changes = rules.sync_rules(s, self.env, now)
        except Exception:
            log.exception("rule sync failed")
            return
        for change in changes:
            trace_call(self.trace, "event", "setting", rules.event_text(change), now)

    async def stop(self) -> None:
        self._stopping = True
        for task in self._loops:
            task.cancel()
        await asyncio.gather(*self._loops, return_exceptions=True)
        if self._gap_task is not None:
            self._gap_task.cancel()
            await asyncio.gather(self._gap_task, return_exceptions=True)
            self._stop_in_gap = True
        self._release(cancel=not self._may_apply())
        self.loops_ok = False
        try:
            await asyncio.wait_for(self._drain_all(), self.drain_timeout)
        except asyncio.TimeoutError:
            log.warning("AI decisions still running at shutdown; cancelled")
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for eng in self.ai_engines().values():
            await eng.cancel()
        await self.notifier.close()

    async def _drain_all(self) -> None:
        await self._drain_tasks()
        for eng in self.ai_engines().values():
            await eng.drain()

    async def _drain_tasks(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
            await asyncio.sleep(0)  # tugas yang sudah selesai baru dihapus di putaran berikutnya

    def _loop_done(self, task: asyncio.Task) -> None:
        if not self._stopping:
            self.loops_ok = False
            log.error("bot loop stopped: %s", task.exception() if not task.cancelled() else "cancelled")

    def _spawn(self, coro, name: str) -> None:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        if task.exception() is not None:
            log.error("%s failed", task.get_name(), exc_info=task.exception())
        self._job_done(_TASK_JOB.get(task.get_name(), task.get_name()),
                       task.exception() is None and task.result() is not False)

    async def _every(self, name: str, step: int, fn, delay: int = 5) -> None:
        """Run fn at each step boundary (+delay). Exceptions are logged; the loop never dies.
        fn returns False when it could not do its work, PENDING when a background task reports the result."""
        while True:
            now = _now()
            await _sleep(next_boundary(now, step, delay) - now)
            try:
                result = await fn(_now())
            except Exception:
                log.exception("%s loop failed", name)
                result = False
            if result is not PENDING:
                self._job_done(name, result is not False, quiet=result is IDLE)

    def _job_done(self, name: str, ok: bool, quiet: bool = False) -> None:
        now = _now()
        job = next((j for j in JOBS if j.name == name), None)
        if job is None:  # bukan pekerjaan di Jadwal, misalnya susulan 15 menit setelah start
            return
        trace_call(self.trace, "job", name, now, ok)
        if not quiet and (job.every >= QUIET_JOB_S or not ok):
            trace_call(self.trace, "event", "job", f"{job.label} {'selesai' if ok else 'gagal'}", now)

    def ai_engines(self) -> dict[str, AIRunner]:
        """The AI accounts and Lonjakan, by account code: everything but the T1 baselines."""
        return {"AI": self.ai} | {eng.account: eng for eng, _ in self._pair()}

    def _pair(self) -> list[tuple[PlannerRunner | FollowRunner, PaperBroker]]:
        """AI Perencana and Lonjakan, whichever this bot runs."""
        return [(eng, broker) for eng, broker in ((self.planner, self.planner_broker), (self.follow, self.follow_broker))
                if eng is not None]

    def _brokers(self) -> list[PaperBroker]:
        """Every paper account."""
        return [self.ai_broker, *(broker for _, broker in self._pair()),
                *(eng.broker for eng in self._t1_engines())]

    def start_period(self, now: int, price: float | None) -> dict:
        """One button for all accounts: end every position and order at `price`, forget plans and the re-entry, then
        start a new paper period, and a new version of AI Perencana and of Lonjakan when the running one has
        trades. One transaction and no
        await, so no price or entry comes in between. PeriodBlocked: nothing changed."""
        if self._blind_from is not None or any(map(self._unchecked, self._failed_from)):
            raise PeriodBlocked("harga yang terlewat masih diperiksa, coba lagi sebentar")
        ended, versions = [], {}
        with self.session_factory() as s:
            for broker in self._brokers():
                if broker.active(s) is None:
                    continue
                if price is None:
                    raise PeriodBlocked("harga live belum tersedia, coba lagi sebentar")
                ev = broker.finish(s, price, now, OWNER)
                t = s.get(Trade, ev.trade_id)
                ended.append({"account": broker.account, "trade_id": t.id, "side": t.side, "kind": ev.kind,
                              "r": t.r_multiple if ev.kind == "PERIOD_END" else None})
            s.query(PlanScenario).filter(PlanScenario.state.in_(scenario.LIVE)).update(
                {"state": scenario.DROPPED, "ended_ts": now, "end_reason": "periode paper baru dimulai"},
                synchronize_session=False)
            put_state(s, "pending_reentry", None)
            for eng, _ in self._pair():
                try:  # detik berikutnya: trade yang baru ditutup tetap masuk versi lama
                    versions[eng.account] = planner_versions.start_new_version(s, now + 1, commit=False, account=eng.account)
                except planner_versions.VersionEmpty:
                    pass
            period = start_new_period(s, now, commit=False)
            out = {"id": period.id, "started_ts": period.started_ts, "ended": ended, "versions": versions}
            s.commit()
        for eng in (*self.ai_engines().values(), *self._t1_engines()):
            try:
                if eng in self.ai_engines().values():
                    eng.period_started(now)
                eng.publish_position()
            except Exception:  # periodenya sudah tersimpan
                log.exception("%s after the new period failed", eng.account)
        return out

    def _drop_scenarios(self, reason: str) -> None:
        """AI Perencana never acts on prices nobody watched. Must not stop the other accounts."""
        if self.planner is None:
            return
        try:
            self.planner.drop_scenarios(reason, _now())
        except Exception:
            log.exception("dropping scenarios failed")

    def _t1_engines(self) -> list[T1Baseline]:
        return [self.t1] + ([self.t1l] if self.t1l is not None else [])

    def _t1_ticks(self) -> list[tuple]:
        return [(eng.account, eng.on_tick) for eng in self._t1_engines()]

    # ---- market data -----------------------------------------------------
    async def on_price(self, price: float, now: int) -> None:
        self.price = price
        self._note_lag(now)
        if self._gap_task is None and self._price_ts and now - self._price_ts > FEED_STALE_S:
            self._start_gap(self._price_ts, GAP)
        elif self._gap_task is None and (since := self._unchecked_since()) is not None and _now() >= self._blind_next:
            self._start_gap(since, GAP, blind=True)
        if self._gap_task is not None:  # broker menunggu sampai celahnya diperiksa
            self._held.append((price, now))
        else:
            await self._process_price(price, now)
            if self.synced():
                self._release()
        if now >= self._pub_ts + 1:
            self._pub_ts = now
            self.hub.publish("tick", {"price": price, "ts": now})

    async def on_blind(self, last: int, now: int, resumed: bool = False) -> None:
        """The deal stream missed last..now while REST prices kept coming. The next price starts the check, also
        during a retry delay when the stream has just resumed."""
        if resumed:
            self._blind_next = 0
        last -= CLOCK_SLACK_S
        self._blind_from = last if self._blind_from is None else min(self._blind_from, last)
        self._blind_to = max(self._blind_to, now)

    def _unchecked_since(self) -> int | None:
        """Start of the earliest stretch whose 1m candles still have to be checked."""
        return min((t for t in (self._blind_from, *self._failed_from.values()) if t is not None), default=None)

    def _missed(self, account: str, since: int) -> None:
        """The 1m candles of this account have to be checked from `since`."""
        if account not in self._failed_from:
            self._hold_end[account] = _now() + 2 * FAILED_HOLD_S
        self._failed_from[account] = min(since, self._failed_from.get(account, since))

    def _hold(self, account: str) -> None:
        self._hold_until[account] = _now() + FAILED_HOLD_S

    def _unchecked(self, account: str | None) -> bool:
        """This account missed prices: a new SL or order now would hide that an old one was hit. Ends after
        FAILED_HOLD_S, so an account that keeps failing does not stop its own steps or a new period for good."""
        return account in self._failed_from and _now() < min(self._hold_until[account], self._hold_end[account])

    async def _blind_failed(self, e: Exception) -> None:
        log.warning("blind stretch check failed: %s: %s", type(e).__name__, e)
        now = _now()
        self._blind_next = now + BLIND_RETRY_S[min(self._blind_fails, len(BLIND_RETRY_S) - 1)]
        self._blind_fails += 1
        self._blind_holes += isinstance(e, CandleHoles)
        self._blind_since = now if self._blind_since is None else self._blind_since
        if now - self._blind_since >= GAP_WAIT_S and not self._blind_told:
            self._blind_told = True
            await self.notifier.send(fmt_error("aliran transaksi MEXC putus dan candle 1 menit gagal diambil, SL dan "
                                               "TP yang tersentuh sebentar mungkin terlewat. Bot terus mencoba"))

    def _blind_done(self, now: int, last: int | None) -> None:
        self._blind_from = None if now >= self._blind_to else now - CLOCK_SLACK_S
        self._blind_next = self._blind_fails = self._blind_holes = 0
        # Selama pemeriksaan tidak ada harga yang diproses, jadi semua akun selesai kecuali yang pemulihannya gagal. Yang
        # itu dicoba lagi dengan jeda, lalu dilepas setelah BROKEN_GIVE_UP_S (sudah dikabarkan).
        for account in set(self._failed_from) - self._broken:
            del self._failed_from[account]
        for account in self._broken:
            if last is None or now - last >= BROKEN_GIVE_UP_S:
                self._failed_from.pop(account, None)
                continue
            if account not in self._failed_from:
                self._hold(account)
            self._missed(account, last)
        if self._broken:
            self._blind_next = _now() + BLIND_RETRY_S[min(self._broken_fails, len(BLIND_RETRY_S) - 1)]
            self._broken_fails += 1
        else:
            self._broken_fails = 0
        self._blind_since, self._blind_told = None, False

    async def _process_price(self, price: float, now: int) -> None:
        self._price_ts = max(self._price_ts, now)
        self._price_at = _now()
        failed = []
        for name, handler in (*((k, eng.on_tick) for k, eng in self.ai_engines().items()), *self._t1_ticks()):
            try:
                await handler(price, now)
            except Exception:
                log.exception("%s on_tick failed", name)
                failed.append(name)
            else:
                if name in self._failing:
                    self._failing.discard(name)
                    self._hold(name)
        if failed:
            self._price_failed(failed, now)
        elif self._tick_fails:  # sudah bisa lagi: periksa segera, tetapi tetap berjarak
            self._tick_fails = 0
            self._blind_next = min(self._blind_next, _now() + BLIND_RETRY_S[0])
        if now - self._state_ts >= TICK_STATE_EVERY:
            self._state_ts = now
            try:
                with self.session_factory() as s:
                    checked = min(now, self._unchecked_since() or now)
                    set_state(s, "last_tick_ts", checked)  # restart: masa yang belum diperiksa ikut diputar ulang
            except Exception:
                log.exception("last_tick_ts write failed")

    def _price_failed(self, accounts: list[str], now: int) -> None:
        """These accounts could not process this price (the database was down, for example). Its 1m candle is checked
        later, like a stretch the deal stream missed; ever later while prices keep failing, so MEXC is not asked at every
        price. Until then their SL, orders and levels stay as they are, the other accounts go on."""
        for name in accounts:
            self._missed(name, now - CLOCK_SLACK_S)
            if name not in self._failing:
                self._failing.add(name)
                self._hold(name)
        if self._blind_next <= _now():
            self._blind_next = _now() + BLIND_RETRY_S[min(self._tick_fails, len(BLIND_RETRY_S) - 1)]
            self._tick_fails += 1

    async def on_kline(self, interval: str, candle: Candle) -> None:
        self.hub.publish("kline", {"tf": _TF_NAME.get(interval, interval), "candle": asdict(candle)})

    # ---- recovery --------------------------------------------------------
    def synced(self) -> bool:
        """Current prices are flowing and every gap has been checked: safe to arm levels and to ask the AI."""
        return self._gap_task is None and not self._late() and (not self._price_at or _now() - self._price_at <= FEED_STALE_S)

    def _late(self) -> bool:
        """Prices arrive, but old ones: more trades than the bot can process, or MEXC sends them late."""
        return self._lag > FEED_LATE_S

    def _clock_skew(self) -> int:
        """How far the server clock runs ahead of MEXC: even the freshest price looks this old."""
        lags = self._lags.extremes(0)
        return int(max(0, lags[1][1])) if lags else 0

    def _note_lag(self, ts: int) -> None:
        at = _now()
        if self.stream.from_rest:  # jam server: selalu terkini, dan tidak berkata apa pun tentang jam MEXC
            self._lag = 0
        else:
            self._lags.add(at, at - ts)
            self._lag = at - ts - self._clock_skew()
        if self._late():
            self._late_since = at if self._late_since is None else self._late_since
            self._late_worst = max(self._late_worst, self._lag)
        elif self._late_since is not None:
            # terkini lagi: jawaban AI yang tertahan atau ditanya selama itu sama basinya dengan saat harga putus
            if max(self._late_worst, at - self._late_since) > FEED_STALE_S:
                self._void_answers()
            self._late_since, self._late_worst = None, 0

    def _void_answers(self) -> None:
        for eng in self.ai_engines().values():
            eng.gaps, eng.gap_reason = eng.gaps + 1, "price_gap"

    async def _checked(self, account: str) -> None:
        """Right before a step that may change an SL, an order or a level: first the prices this account missed."""
        if self._unchecked(account):
            await self.wait_price(account)

    async def wait_price(self, account: str | None = None) -> bool:
        """Wait for the next current price with every gap checked, also what `account` failed to process. Whatever
        changes an order, an SL or a T1 level right after it can only be touched by later prices. False: no feed is running yet, nothing to wait for."""
        while True:
            if self._stopping:
                if self._may_apply() and not self._unchecked(account):
                    return False
                raise asyncio.CancelledError  # shutdown mid-outage: the next start replays the gap first
            if self._gap_task is None and not self._price_at:
                return False
            fut = asyncio.get_running_loop().create_future()
            self._waiters.append((account, fut))
            await fut
            if not self._unchecked(account):  # harga sesudah yang melepasnya bisa gagal sebelum langkah ini lanjut
                return True

    def _may_apply(self) -> bool:
        return not self._stop_in_gap and self.synced()

    def _release(self, cancel: bool = False) -> None:
        """Let the waiting steps go on, except those of an account with unchecked prices: they wait on, and are cancelled
        at shutdown."""
        waiters, self._waiters = self._waiters, []
        for account, fut in waiters:
            if fut.done():
                continue
            if cancel or (self._stopping and self._unchecked(account)):
                fut.cancel()
            elif self._unchecked(account):
                self._waiters.append((account, fut))
            else:
                fut.set_result(None)

    def _start_gap(self, last: int | None, note: str, blind: bool = False) -> None:
        if last is not None:
            last = min(last, self._unchecked_since() or last)
        self._blind_run = blind
        if not blind:  # harga REST tetap datang: jawaban AI yang sedang ditunggu masih berlaku
            self._void_answers()
        self._gap_task = asyncio.create_task(self._fill_gap(last, note, blind))

    async def _fill_gap(self, last: int | None, note: str, blind: bool = False) -> None:
        """Replay the 1m candles of a price gap, then the prices held meanwhile. Gives up GAP_WAIT_S after live
        prices are back, so an open position is never left without them. `blind`: prices never stopped, only the
        deal stream did. One attempt, on_price starts the next one."""
        holes, first, live_at = 0, 0, None
        try:
            while True:
                seen = len(self._held)
                if seen and live_at is None:
                    live_at = _now()
                now = max(ts for _, ts in self._held) if self._held else _now()
                try:
                    fails = self._blind_holes if blind else holes
                    await self.recover(now, last, note, strict=True, holes_ok=fails >= HOLE_TRIES - 1, blind=blind)
                    first = max(0, seen - 1)  # yang lebih awal sudah tercakup candle-nya
                    self._blind_done(now, last)
                    break
                except Exception as e:
                    holes += isinstance(e, CandleHoles)
                    if blind:
                        await self._blind_failed(e)
                        break
                    log.warning("price gap recovery failed: %s: %s", type(e).__name__, e)
                if live_at is not None and _now() - live_at >= GAP_WAIT_S:
                    await self.notifier.send(fmt_error("celah harga tidak bisa diperiksa, SL dan TP di jeda itu "
                                                       "mungkin terlewat"))
                    self._drop_scenarios("harga yang terlewat tidak bisa diperiksa")
                    break
                await _sleep(RETRY_S)
            del self._held[:first]
            live = bool(self._held)
            while self._held:
                await self._process_price(*self._held.pop(0))
            self._price_ts = max(self._price_ts, now)
            self._price_at = _now()
            self._gap_task = None
            if live and self.synced():
                self._release()
        except Exception:
            log.exception("price gap handling failed")
            self._drop_scenarios("harga yang terlewat tidak bisa diperiksa")
        finally:
            self._held.clear()
            self._gap_task = None

    async def recover(self, now: int, last: int | None = None, note: str = DOWN, strict: bool = False,
                      holes_ok: bool = True, blind: bool = False) -> None:
        """Replay 1m candles since the last tick through the brokers (exits, fills, expiry, time stop), the
        running one included. AI triggers are not replayed. `strict`: raise when the newest candle is missing.
        Without `holes_ok` missing minutes raise too, with it they are reported. `blind`: a short stretch whose live
        prices are waiting, so the download gets less time and no answer at all is a failure."""
        if last is None:
            with self.session_factory() as s:
                last = get_state(s, "last_tick_ts")
        if not last:
            self._replay_scenarios([], 0, now)
            return
        start = last // 60 * 60
        first = self._scenario_start(start)
        got = [c for c in await asyncio.wait_for(self.feed.klines("Min1", first, now),
                                                    BLIND_FETCH_S if blind else FETCH_TIMEOUT_S)
               if c.time <= now]
        candles = [c for c in got if c.time >= start]
        if blind and not candles:
            raise CandleHoles("candle 1 menit belum ada")
        if strict and (now - last >= 60 or (blind and now // 60 > last // 60)):
            check_fresh(closed_only(candles, 60, now), 60, now)
            if has_holes(candles, 60) or candles[0].time > start:
                if not holes_ok:
                    raise CandleHoles("candle 1 menit tidak lengkap")
                await self.notifier.send(fmt_error("sebagian candle 1 menit tidak tersedia, SL dan TP di menit itu "
                                                   "mungkin terlewat"))
        due = await self._missed_funding(last, now)
        msgs: list[tuple[str, str, int, int, str]] = []
        broken = self._broken = set()  # akun yang pemulihannya gagal
        try:
            for c in candles:
                while due and due[0].next_settle_ts <= c.time:
                    self._settle(due.pop(0), c.open, c.time)
                end = min(c.time + 60, now)
                part = _replayable(self.ai_broker, c)
                if part is not None:
                    msgs += self._recovery_msgs("Paper Broker", self.ai_broker.replay_candle(part, end), note)
                for eng in self._t1_engines():
                    part = _replayable(eng.broker, c)
                    if part is not None:
                        msgs += self._recovery_msgs(eng.label, eng.replay_candle(part, end), note)
                for eng, broker in self._pair():  # paling akhir dan terpisah: gagalnya tidak boleh menahan akun lain
                    if eng.account in broken:
                        continue
                    try:
                        part = _replayable(broker, c)
                        if part is not None:
                            msgs += self._recovery_msgs("Paper Broker", broker.replay_candle(part, end), note)
                    except Exception:
                        log.exception("%s recovery failed", eng.account)
                        broken.add(eng.account)
            for f in due if candles else ():  # jatuh di menit yang candle-nya belum ada
                self._settle(f, candles[-1].close, now)
            self._replay_scenarios(got, first, now)
        finally:  # a trade closed before a failure is not replayed again, so its message goes out now
            log.info("recovery: %d 1m candles, %d events", len(candles), len(msgs))
            if msgs:
                for account, eng in self.ai_engines().items():
                    try:
                        eng.publish_position()
                    except Exception:
                        log.exception("%s publish failed", account)
            for actor, text_, ts, trade_id, account in msgs:
                await self.notifier.send(text_)
                self.hub.publish("activity", activity(actor, text_, ts, trade_id=trade_id, account=account))
                trace_call(self.trace, "event", "order", text_.split("\n")[0], ts, account)
            for eng, _ in self._pair():
                if eng.account not in broken:
                    self._broken_told.discard(eng.account)
                elif eng.account not in self._broken_told:  # sekali per gangguan
                    self._broken_told.add(eng.account)
                    await self.notifier.send(fmt_error(f"pemulihan akun {eng.label} gagal, SL dan TP di jeda itu mungkin "
                                                       "terlewat"))

    def _scenario_start(self, start: int) -> int:
        try:
            return start if self.planner is None else self.planner.replay_start(start)
        except Exception:
            log.exception("scenario replay start failed")
            return start

    def _replay_scenarios(self, candles: list[Candle], start: int, now: int) -> None:
        """Scenarios survive a restart or price gap only when every minute since `start` can be checked; the minute
        still running may be missing. Must not stop the other accounts."""
        if self.planner is None or not self.planner.scenarios:
            return
        if (not candles or candles[0].time > start or has_holes(candles, 60)
                or now - candles[-1].time >= 120):
            self._drop_scenarios("data harga yang terlewat tidak lengkap")
            return
        try:
            self.planner.replay_scenarios(candles, now)
        except Exception:
            log.exception("scenario replay failed")
            self._drop_scenarios("harga yang terlewat tidak bisa diperiksa")

    async def _missed_funding(self, last: int, now: int) -> list[Funding]:
        """Settlements not charged yet up to `now`, oldest first, with the rates MEXC settled. Never raises: SL and
        TP come first."""
        known = self._funding
        if known is not None and known.next_settle_ts > now and last >= known.next_settle_ts - FUNDING_LOOKBACK_S:
            return []
        with self.session_factory() as s:
            done = get_state(s, "funding_settled_ts")
        start = last if done is None else max(done, last - FUNDING_LOOKBACK_S)
        fallback = [known] if known is not None and known.next_settle_ts <= now else []
        try:
            got = await asyncio.wait_for(self.feed.funding_history(start, now), FUNDING_TIMEOUT_S)
        except Exception as e:
            log.warning("funding history failed: %s: %s", type(e).__name__, e)
            await self.notifier.send(fmt_error("riwayat funding gagal diambil, biaya funding di jeda itu mungkin "
                                               "tidak tercatat"))
            return fallback
        return got + [f for f in fallback if all(f.next_settle_ts != g.next_settle_ts for g in got)]

    def _recovery_msgs(self, actor: str, events: list[BrokerEvent],
                       note: str) -> list[tuple[str, str, int, int, str]]:
        """Synchronous snapshot of each event's message, marked with `note` (why it is late)."""
        out = []
        for ev in events:
            with self.session_factory() as s:
                t = s.get(Trade, ev.trade_id)
                balance = s.get(Account, t.account).balance
            if ev.kind == "FILLED":
                msg = fmt_filled(t)
            elif ev.kind == "EXPIRED":
                msg = fmt_expired(t)
            elif ev.kind in CLOSE_KINDS:
                msg = fmt_closed(t, balance=balance)
            else:
                msg = f"{ev.kind} @ {ev.price:.1f}"
            out.append((actor, f"{msg}\n{note}", ev.ts, t.id, t.account))
        return out

    # ---- timed steps -----------------------------------------------------
    async def _hour_step(self, now: int):
        if await self.wait_price():  # juga menunggu harga pertama setelah start
            now = max(now, _now())
        if self.price is None:
            return False
        self._spawn(self._hour_close(now), "AI hour close")
        return PENDING

    async def _catch_up_hour(self, started: int) -> None:
        """An hourly check that fell in a restart, or was cut off by it, runs at the first live price. `started`: when
        the regular jobs were scheduled; their first run is the hour after this one."""
        boundary = started // H * H
        with self.session_factory() as s:
            done = get_state(s, HOUR_CHECKED)
        if done is None or done >= boundary or started - boundary >= HOUR_CATCH_UP_S:
            return
        if started < boundary + HOUR_DELAY_S:
            await _sleep(boundary + HOUR_DELAY_S - started)
        await self.wait_price()
        if self.price is not None:
            self._spawn(self._hour_close(max(started, _now()), only=boundary), "AI hour close")

    async def _hour_close(self, now: int, only: int | None = None) -> None:
        """`only`: a catch-up of this hour. It is given up once waiting took it past HOUR_CATCH_UP_S."""
        while True:
            gaps = self.ai.gaps
            try:
                await self.market.refresh_atr(now)
            except Exception:
                log.exception("ATR refresh failed")
            if await self.wait_price():  # mengambil ATR bisa lama: trailing hanya digeser pada harga live
                now = max(now, _now())
            if self.ai.gaps == gaps:
                break  # harga tidak putus selama menunggu, jadi ATR masih baru
        if only is not None and now - only >= HOUR_CATCH_UP_S:
            return
        boundary = now // H * H
        held = self.planner is not None and self._unchecked(self.planner.account)
        if not held:  # sebelum akun AI, yang bisa menunggu jawaban lama
            await self._planner_trail(now)
        try:
            t = self.ai_broker.active_trade() if only is not None else None
            if t is None or t.filled_ts is None or t.filled_ts < only:  # posisi dari jam ini belum waktunya dinilai
                await self._checked(self.ai_broker.account)
                await self.ai.on_hour_close(max(now, _now()), self.price)
        finally:
            if held:
                await self._planner_trail(now)
        with self.session_factory() as s:  # terakhir: cek yang terputus oleh restart diulang
            if (get_state(s, HOUR_CHECKED) or 0) < boundary:
                set_state(s, HOUR_CHECKED, boundary)

    async def _planner_trail(self, now: int) -> None:
        if self.planner is None:
            return
        try:
            await self._checked(self.planner.account)
            await self.planner.on_hour_trail(max(now, _now()))
        except Exception:
            log.exception("AI Perencana trailing failed")

    async def _four_hour_step(self, now: int, tries: int = ARM_TRIES, wait: bool = True) -> bool:
        """New T1 levels, set right after a live price from after the 4h close: every earlier price has then been
        checked against the old levels."""
        if wait and await self.wait_price():
            now = max(now, _now())
        while True:
            try:
                c4h = await fetch_closed(self.feed, "Hour4", N_4H, now, tries)
            except Exception:
                if tries > 1:
                    await self.notifier.send(fmt_error("level T1 gagal diperbarui, memakai level sebelumnya"))
                raise
            if not wait or not await self.wait_price():
                break
            now = max(now, _now())
            if now - (c4h[-1].time + STEP["Hour4"]) < STEP["Hour4"]:
                break  # belum ada candle 4 jam yang lebih baru selama menunggu
        ok = True
        for eng in sorted(self._t1_engines(), key=lambda e: self._unchecked(e.account)):  # yang harus menunggu terakhir
            try:  # satu mesin gagal tidak boleh menahan arm mesin lain
                if wait:
                    await self._checked(eng.account)
                eng.on_4h_close(c4h, now)
            except Exception:
                log.exception("%s 4h close failed", eng.account)
                ok = False
        return ok

    async def _five_min_step(self, now: int):
        if self.price is None:
            return False
        if not self.synced():
            if not (self._blind_run if self._gap_task is not None else
                    self._late() and _now() - self._price_at <= FEED_STALE_S):
                return False
            await self.wait_price()  # pemeriksaan singkat atau harga telat, bukan harga yang putus
            now = max(now, _now())
        for eng, _ in self._pair() if self._blind_from is None else ():  # harga yang terlewat dicek dulu dengan SL lama
            if self._unchecked(eng.account):
                continue
            try:
                await eng.on_5m_trail(now)
            except Exception:
                log.exception("%s spike trailing failed", eng.account)
        c5 = closed_only(await self.feed.klines("Min5", now - N_5M * 300, now), 300, now)
        self._spawn(self.ai.on_5m_close(c5, now, self.price), "AI 5m close")
        return PENDING

    async def _planner_step(self, now: int, only: int | None = None):
        """_start_15m; a failure before the accounts had their turn belongs to both."""
        try:
            out = await self._start_15m(now, only)
        except Exception:
            self.failed_15m = set()
            raise
        if out is False:
            self.failed_15m = set()
        return out

    async def _start_15m(self, now: int, only: int | None):
        """The 15m candle that just closed, in the background: first Lonjakan, then AI Perencana with its scenarios, its
        position, or a new plan. `only`: a catch-up for who missed that 15m close; given up when waiting took it past
        that candle, the next one has its own run."""
        if not self._pair():
            return IDLE
        if self.price is None and await self.wait_price():  # harga pertama setelah start
            now = max(now, _now())
        if self.price is None:
            return False
        with self.session_factory() as s:
            settings = load_settings(s)
        due = [eng for eng, broker in self._pair()
               if (settings.bot_enabled and getattr(settings, eng.switch)) or broker.active_trade() is not None]
        if self.planner not in due:
            self._drop_scenarios("AI Perencana sedang dimatikan")
        if only is not None:
            due = [eng for eng in due if eng.missed_15m(now)]
        if not due:
            return IDLE
        c15: list[Candle] = []
        for _ in range(2):  # kedua kali bila menunggu harga melewati batas 15 menit berikutnya
            boundary = now // CANDLE_S * CANDLE_S
            spike_task = asyncio.create_task(self.market.load_spike(now))  # bersamaan, supaya entry tidak tertahan
            if self.planner in due and self.planner.scenarios:
                try:
                    c15 = await fetch_closed(self.feed, "Min15", N_PLAN_15M, now, CONTEXT_TRIES)
                except Exception:  # tidak ada yang bisa dikonfirmasi, tetapi posisi dan rencana tetap diurus
                    log.exception("15m candles for AI Perencana failed")
            try:
                await asyncio.wait_for(spike_task, SPIKE_WAIT_S)
            except TimeoutError:
                log.warning("spike check took too long, the last known spike is used")
            if await self.wait_price():
                now = max(now, _now())
            if now // CANDLE_S * CANDLE_S == boundary:
                break
        if only is not None and now // CANDLE_S * CANDLE_S != only:
            return False
        self._spawn(self._close_15m(due, c15, now), "AI Perencana 15m")
        return PENDING

    async def _close_15m(self, due: list, c15: list[Candle], now: int) -> None:
        """Lonjakan first: its entry decides what AI Perencana may still do on this candle. Its failure is reported after
        AI Perencana had its turn."""
        failed, accounts = None, set()
        if self.follow in due:
            try:
                if self.planner is not None and self.planner.broker.active_trade() is not None:
                    await self._checked(self.planner.account)  # lonjakan bisa menutup posisinya
                await self._checked(self.follow.account)
                await self.follow.on_15m_close(max(now, _now()), self.price)
            except Exception as e:
                failed = e
                accounts.add(self.follow.account)
        if self.planner in due:
            try:
                await self._checked(self.planner.account)
                await self.planner.on_15m_close(c15, max(now, _now()), self.price)
            except Exception:
                self.failed_15m = accounts | {self.planner.account}
                if failed is not None:
                    log.error("SPK 15m close failed", exc_info=failed)
                raise
        self.failed_15m = accounts  # baru diganti saat selesai, bersama status pekerjaannya
        if failed is not None:
            raise failed

    async def _catch_up_15m(self, started: int) -> None:
        """A 15m close that fell while the bot was restarting is checked at the first live price, not 15 minutes later.
        `started`: when the regular jobs were scheduled; their first run is the close after this one."""
        boundary = started // CANDLE_S * CANDLE_S
        if not any(eng.missed_15m(started) for eng, _ in self._pair()):
            return
        if started < boundary + PLANNER_DELAY_S:
            await _sleep(boundary + PLANNER_DELAY_S - started)
        await self.wait_price()
        if self.price is not None and _now() < boundary + CANDLE_S:
            await self._planner_step(max(started, _now()), only=boundary)

    async def _spike_step(self, now: int) -> None:
        """Notifikasi lonjakan harga di candle 15m tutup, maksimal satu per arah tiap COOLDOWN_S. Tidak ada order."""
        c15 = await fetch_closed(self.feed, "Min15", N_15M + 2, now, CONTEXT_TRIES)
        c1h = await fetch_closed(self.feed, "Min60", N_ATR, now, CONTEXT_TRIES)
        spike = spike_signal(c15, c1h, now)
        if spike is None:
            return
        with self.session_factory() as s:
            sent = get_state(s, "spike_alerts") or {}
            if now - sent.get(spike.side, 0) < COOLDOWN_S:
                return
            set_state(s, "spike_alerts", sent | {spike.side: now})
        msg = fmt_spike(spike)
        self.hub.publish("activity", activity("Market Feed", msg, now))
        trace_call(self.trace, "event", "job", msg.split("\n")[0], now)
        await self.notifier.send(msg)

    async def _funding_step(self, now: int) -> None:
        """Apply funding once per settlement (remembered in bot_state). The rate moves until it is settled, so it
        is loaded again every minute; one failed refresh keeps the last one."""
        f = self._funding
        if f is None or now < f.next_settle_ts:
            try:
                new = await self.feed.funding()
                if f is None or _now() < f.next_settle_ts or new.next_settle_ts == f.next_settle_ts:
                    self._funding = new  # jawaban yang lewat waktunya tidak boleh menimpa funding yang belum dihitung
            except Exception as e:
                if f is None:
                    raise
                log.warning("funding refresh failed: %s: %s", type(e).__name__, e)
            return
        if self.price is None or not self.synced():
            return
        self._settle(f, self.price, now)
        self._funding = await self.feed.funding()

    def _settle(self, f: Funding, price: float, now: int) -> None:
        """Charge one settlement to every open position, once."""
        with self.session_factory() as s:
            done = get_state(s, "funding_settled_ts") or 0
            if f.next_settle_ts > done:
                self.ai_broker.apply_funding(f.rate, price, now, f.next_settle_ts)
                for broker in self._brokers()[1:]:
                    try:  # gagal di satu akun: lewati akun itu, jangan ulang (dobel) funding akun lain
                        broker.apply_funding(f.rate, price, now, f.next_settle_ts)
                    except Exception:
                        log.exception("%s funding failed", broker.account)
                set_state(s, "funding_settled_ts", f.next_settle_ts)
                log.info("funding %.6f applied at %d", f.rate, f.next_settle_ts)

    async def _feed_step(self, now: int) -> None:
        age = now - max(self.stream.last_tick_ts, self.started_at or 0)
        then, self._cpu = self._cpu, (time.monotonic(), time.process_time())
        was = self._feed
        if self._late() != self._late_shown:
            self._late_shown = self._late()
            self.hub.publish("status", self.health())
        if age > FEED_STALE_S:  # transaksi masih masuk tetapi jamnya lama: telat, bukan putus
            state = LATE if now - self.stream.ws_tick_at <= FEED_LATE_S else STOPPED
            if was == STOPPED:
                state = STOPPED  # mengejar setelah putus: satu gangguan yang sama
        else:  # belum pulih sebelum harganya benar-benar terkini, supaya pesannya tidak bolak-balik
            state = was if age - self._clock_skew() > FEED_LATE_S else None
        if state == was:
            return
        self._feed = state
        msg = FEED_TEXT[state]
        # CPU mendekati 100% berarti bot yang kalah cepat; rendah berarti MEXC atau jaringan yang telat
        log.warning("Market Feed: %s (umur harga %d detik, CPU bot %.0f%%)", msg.split("\n")[0], age,
                    100 * (self._cpu[1] - then[1]) / max(self._cpu[0] - then[0], 0.001))
        trace_call(self.trace, "event", "job", msg.split("\n")[0], now)
        self.hub.publish("status", self.health())
        await self.notifier.send(msg)

    async def _oi_step(self, now: int) -> None:
        t = await self.feed.ticker()
        with self.session_factory() as s:
            s.merge(OISnapshot(ts=now, hold_vol=t.hold_vol, price=t.price))
            s.commit()

    async def _equity_step(self, now: int) -> bool | None:
        if self.price is None:
            return False
        unreal = {}  # dibaca sebelum transaksi dibuka: tiap broker memakai sesinya sendiri
        for broker in self._brokers():
            t = broker.active_trade()
            unreal[broker.account] = broker.unrealized_r(t, self.price) * t.risk_usdt if t is not None else 0.0
        with self.session_factory() as s:
            for account, value in unreal.items():
                s.add(EquitySnapshot(ts=now, account=account, balance=s.get(Account, account).balance, unrealized=value))
            s.commit()

    async def _counterfactual_step(self, now: int) -> None:
        async def fetch_1m(start: int, end: int) -> list[Candle]:
            return closed_only(await self.feed.klines("Min1", start, end), 60, now)

        async def fetch_funding(start: int, end: int) -> list[tuple[int, float]]:
            return [(f.next_settle_ts, f.rate) for f in await self.feed.funding_history(start, end)]

        with self.session_factory() as s:  # dilepas selama menunggu MEXC
            await resolve_counterfactuals(s, fetch_1m, self.ai_broker.fees, now, fetch_funding)

    async def _report_step(self, now: int) -> None:
        """Rapor keputusan AI Perencana. Hanya membaca trade dan skenario, dan menulis tabelnya sendiri."""
        if self.planner is None:
            return

        async def fetch(interval: str, start: int, end: int) -> list[Candle]:
            return closed_only(await self.feed.klines(interval, start, end), STEP[interval], now)

        async def fetch_funding(start: int, end: int) -> list[tuple[int, float]]:
            return [(f.next_settle_ts, f.rate) for f in await self.feed.funding_history(start, end)]

        await update_report(self.session_factory, fetch, fetch_funding, self.planner_broker.fees, self.market.mmr,
                            self.env.liq_buffer_pct, now)

    # ---- health ------------------------------------------------------------
    def health(self) -> dict:
        try:
            with self.session_factory() as s:
                s.execute(text("SELECT 1"))
            db = True
        except Exception:
            db = False
        last = self.stream.last_tick_ts
        age = _now() - last if last else None
        ok = db and self.loops_ok and age is not None and age <= FEED_STALE_S
        return {"status": "ok" if ok else "degraded", "db": db, "feed_connected": self.stream.connected,
                "last_tick_age_s": age, "feed_late": self._feed == LATE or self._late(), "loops_ok": self.loops_ok}
