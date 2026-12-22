"""Driver replay satu jendela: mesin bot asli + jam buatan, di atas Series sintetis dan ScriptedLLM."""
import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import create_engine as sa_create_engine
from sqlalchemy.orm import Session

import bot.db
from bot.ai.llm import LLMError, LLMResult
from bot.config import Env
from bot.market.types import Candle
from bot.models import AIDecision, BotState, Counterfactual, PaperPeriod, Setting, Trade, TradeEvent
from bot.replay.data import Mask, Series, tick_path
from bot.replay.driver import WindowResult, run_window
from bot.replay.llm import CountingLLM

H = 3600
DAY = 86400
# Jam tersamar jauh dari jam dinding (2032): kebocoran time.time() langsung terlihat di luar rentang.
START = 1_970_000_000 // DAY * DAY + 17 * H  # 00:00 WIB, jendela uji muat dalam satu hari WIB
WARMUP_H = 240  # > 55 candle 4h untuk T1, > 15 candle 1h untuk ATR
BASE = 100_000.0


LONG_OK = {"trend_4h": "UP", "trend_1d": "UP", "allowed": "LONG"}


@pytest.fixture(autouse=True)
def trend_allows_long(monkeypatch):
    """Seri sintetis tidak dirancang untuk filter tren; uji mesin replay dengan arah LONG diizinkan."""
    monkeypatch.setattr("bot.market.context.trend_filter", lambda *a: dict(LONG_OK))


@dataclass(frozen=True)
class W:
    """Pengganti Window dengan panjang bebas (Window asli selalu 14 hari)."""
    name: str
    start: int
    end: int


def wiggle(t: int, amp: float) -> float:
    return amp * math.sin(2 * math.pi * t / (2 * H))


def make_series(hours: int, after, funding=None) -> Series:
    """5m dari fungsi harga; 1h/4h/1d hasil agregasi. Pemanasan berayun lebar (kanal T1 lebar)."""
    def price(t: int) -> float:
        return BASE + wiggle(t, 300) if t <= START else after(t - START)

    t0 = START - WARMUP_H * H
    c5 = []
    for t in range(t0, START + hours * H, 300):
        o, mid, c = price(t), price(t + 150), price(t + 300)
        c5.append(Candle(t, o, max(o, mid, c) + 5, min(o, mid, c) - 5, c, 10.0))

    def agg(step: int) -> list[Candle]:
        out: dict[int, list[Candle]] = {}
        for c in c5:
            out.setdefault(c.time // step * step, []).append(c)
        return [Candle(k, v[0].open, max(x.high for x in v), min(x.low for x in v), v[-1].close,
                       sum(x.volume for x in v)) for k, v in sorted(out.items())]

    return Series(c5m=c5, c1h=agg(H), c4h=agg(4 * H), c1d=agg(DAY), funding=funding or [])


def flat(dt: int) -> float:
    return BASE + wiggle(dt, 150)


def section(user: str, prefix: str) -> dict:
    line = next(x for x in user.splitlines() if x.startswith(prefix))
    return json.loads(line[len(prefix):])


class ScriptedLLM:
    """Jawaban dari isi prompt. Menyimpan setiap (jenis, prompt user) yang diterima."""

    def __init__(self, entry=None, manage=None, error=False):
        self.entry, self.manage, self.error = entry, manage, error
        self.prompts: list[tuple[str, str]] = []

    async def chat(self, model, system, user):
        kind = "ENTRY" if system.startswith("Kamu adalah Entry Agent") else "MANAGE"
        self.prompts.append((kind, user))
        if self.error:
            raise LLMError("LLM HTTP 500")
        ctx, status = section(user, "Konteks pasar: "), section(user, "Status bot: ")
        if kind == "ENTRY":
            ans = self.entry(ctx, status) if self.entry else {"action": "NO_TRADE", "reason": "uji"}
        else:
            ans = self.manage(ctx, status) if self.manage else {"action": "HOLD", "reason": "uji"}
        return LLMResult(json.dumps(ans), 100, 20, 0)

    def count(self, kind: str) -> int:
        return sum(1 for k, _ in self.prompts if k == kind)


def long_at(sl_atr: float, tp_atr: float, once: bool = False):
    used = []

    def answer(ctx, status):
        if once and used:
            return {"action": "NO_TRADE", "reason": "uji"}
        used.append(1)
        p, atr = ctx["price"], status["risk_rules"]["atr14_1h"]
        return {"action": "LONG", "entry": p, "stop_loss": round(p - sl_atr * atr, 1),
                "take_profit": round(p + tp_atr * atr, 1), "reason": "uji"}
    return answer


def env(**kw) -> Env:
    return Env(_env_file=None, **kw)


async def run(tmp_path, hours, after, llm, window_h, settings=None, max_calls=None, funding=None,
              e=None) -> tuple[WindowResult, CountingLLM]:
    counting = CountingLLM(llm, max_calls)
    series = make_series(hours, after, funding)
    res = await run_window(W("uji", START, START + window_h * H), series, Mask.none(), counting,
                           {"llm_model": "uji-model", **(settings or {})}, tmp_path / "r" / "uji.db",
                           e or env())
    return res, counting


def db(res: WindowResult) -> Session:
    return Session(sa_create_engine(f"sqlite:///{res.db_path}"))


def assert_fake_clock(res: WindowResult) -> None:
    """Semua waktu di database berasal dari jam buatan (rentang jendela tersamar), bukan jam dinding."""
    with db(res) as s:
        lo, hi = res.started_ts, res.ended_ts
        assert s.query(PaperPeriod).one().started_ts == lo
        for d in s.query(AIDecision):
            assert lo <= d.ts <= hi, d.ts
        for t in s.query(Trade):
            for ts in (t.created_ts, t.filled_ts, t.closed_ts):
                assert ts is None or lo <= ts <= hi, ts
            if t.filled_ts is not None:
                assert t.filled_ts >= t.created_ts
            if t.closed_ts is not None and t.filled_ts is not None:
                assert t.closed_ts >= t.filled_ts
        for ev in s.query(TradeEvent):
            assert lo <= ev.ts <= hi, ev.ts


# ---------------------------------------------------------------------------------------------

async def test_entry_then_tp_closes_trade_with_positive_r(tmp_path):
    llm = ScriptedLLM(entry=long_at(1.0, 2.0, once=True))
    res, _ = await run(tmp_path, 12, lambda dt: BASE + wiggle(dt, 100) + dt / H * 900, llm, 6,
                       settings={"max_hold_hours": 4})
    with db(res) as s:
        ai = s.query(Trade).filter_by(account="AI").all()
        assert len(ai) == 1
        assert ai[0].status == "CLOSED" and ai[0].exit_reason == "TP" and ai[0].r_multiple > 0
        entry = s.query(AIDecision).filter_by(role="ENTRY").order_by(AIDecision.id).first()
        assert entry.status == "ACCEPTED" and entry.action == "LONG"
        assert entry.ts == START + H + 5  # jam pertama jendela, jeda loop 5 detik
        assert entry.model == "uji-model"
    assert res.stopped is None and res.calls == llm.count("ENTRY") + llm.count("MANAGE")
    assert res.prompt_tokens == 100 * res.calls and res.completion_tokens == 20 * res.calls
    assert_fake_clock(res)


def slow_drop(dt: int) -> float:
    return BASE + wiggle(dt, 40) - max(0, dt - H) / H * 250


async def test_manage_called_on_hour_close_and_near_sl(tmp_path):
    llm = ScriptedLLM(entry=long_at(1.0, 3.0, once=True))
    res, _ = await run(tmp_path, 10, slow_drop, llm, 5)
    with db(res) as s:
        triggers = {d.trigger for d in s.query(AIDecision).filter_by(role="MANAGE")}
        assert {"HOUR_CLOSE", "EMERGENCY_NEAR_SL"} <= triggers
        t = s.query(Trade).filter_by(account="AI").one()
        assert t.exit_reason == "SL"
    assert_fake_clock(res)


async def test_daily_brake_blocks_entry_after_losing_streak(tmp_path):
    llm = ScriptedLLM(entry=long_at(0.5, 1.0))
    res, _ = await run(tmp_path, 12, lambda dt: BASE + wiggle(dt, 40) - dt / H * 700, llm, 8,
                       settings={"sl_cooldown_minutes": 0, "max_hold_hours": 2})
    with db(res) as s:
        ai = s.query(Trade).filter_by(account="AI").order_by(Trade.id).all()
        assert [t.exit_reason for t in ai] == ["SL", "SL", "SL"]
        assert s.query(AIDecision).filter_by(role="ENTRY").count() == 3
        last_sl = ai[-1].closed_ts
        notified = json.loads(s.get(BotState, "brakes_notified").value)
        assert "losing_streak" in notified["reasons"]
    assert llm.count("ENTRY") == 3  # 4 jam tutup berikutnya di jendela: tidak ada panggilan Entry
    assert last_sl < START + 5 * H
    assert_fake_clock(res)


def _label(ts: int, daily: bool = False) -> str:
    iso = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return iso[5:10] if daily else f"{iso[5:10]} {iso[11:16]}"


async def test_ai_never_sees_unclosed_candle(tmp_path):
    llm = ScriptedLLM(entry=long_at(1.0, 3.0, once=True))
    await run(tmp_path, 10, slow_drop, llm, 5)
    c5 = {c.time: c for c in make_series(10, slow_drop).c5m}
    kinds = {k for k, _ in llm.prompts}
    assert kinds == {"ENTRY", "MANAGE"} and len(llm.prompts) >= 4
    for _, user in llm.prompts:
        ctx = section(user, "Konteks pasar: ")
        now = int(datetime.strptime(ctx["time_utc"], "%Y-%m-%dT%H:%M:%SZ")
                  .replace(tzinfo=timezone.utc).timestamp())
        # candle terakhir di prompt = candle terakhir yang sudah tutup pada `now`, tidak lebih baru
        assert ctx["candles_1h"][-1][0] == _label(now // H * H - H)
        assert ctx["candles_4h"][-1][0] == _label(now // (4 * H) * 4 * H - 4 * H)
        assert ctx["candles_1d"][-1][0] == _label(now // DAY * DAY - DAY, daily=True)
        # harga di prompt = tick terakhir pada `now` (di batas b+5: tick pertama candle b), bukan harga nanti
        c = c5[now // 300 * 300]
        assert ctx["price"] == round(tick_path(c)[(now - c.time) // 10][1], 1)


async def test_open_position_runs_past_window_end_without_new_entries(tmp_path):
    llm = ScriptedLLM(entry=long_at(2.5, 5.0))  # selalu ingin LONG: entry baru harus diblokir setelah end
    end = START + 4 * H
    res, _ = await run(tmp_path, 14, flat, llm, 4, settings={"max_hold_hours": 6})
    with db(res) as s:
        ai = s.query(Trade).filter_by(account="AI").all()
        assert len(ai) == 1
        t = ai[0]
        assert t.status == "CLOSED" and t.exit_reason == "TIME" and t.closed_ts > end
        assert all(x.created_ts < end for x in s.query(Trade))
        after = s.query(AIDecision).filter(AIDecision.ts >= end).all()
        assert after and all(d.role == "MANAGE" for d in after)
        assert json.loads(s.get(Setting, "bot_enabled").value) is False
    assert t.closed_ts <= res.ended_ts < end + 6 * H + H
    assert_fake_clock(res)


async def test_max_calls_stops_cleanly_and_marks_result(tmp_path):
    llm = ScriptedLLM(entry=long_at(2.5, 5.0, once=True))
    res, counting = await run(tmp_path, 10, flat, llm, 6, max_calls=2)
    assert res.stopped == "max_calls"
    assert res.calls == 2 == counting.calls
    assert res.db_path.exists()
    with db(res) as s:
        t = s.query(Trade).filter_by(account="AI").one()
        assert t.status == "OPEN"
        assert s.query(AIDecision).count() == 2
    assert res.ended_ts < START + 6 * H
    assert_fake_clock(res)


async def test_llm_errors_recorded_failed_and_replay_continues(tmp_path):
    llm = ScriptedLLM(error=True)
    res, _ = await run(tmp_path, 8, flat, llm, 3)
    assert res.stopped is None and res.calls == 0
    with db(res) as s:
        rows = s.query(AIDecision).all()
        assert len(rows) == 2  # jam tutup ke-1 dan ke-2 (jam ke-3 = end, entry sudah mati)
        assert all(d.status == "FAILED" and d.action == "FAILED" for d in rows)
        assert s.query(Trade).filter_by(account="AI").count() == 0
    assert llm.count("ENTRY") == 4  # satu ulangan per keputusan, seperti live
    assert_fake_clock(res)


async def test_t1_runs_alongside_and_funding_applied_once_per_settle(tmp_path):
    funding = [(START + k * 8 * H, 0.0001 * (k + 1)) for k in range(-30, 4)]
    series_fn = lambda dt: BASE + wiggle(dt, 60) + dt / H * 700  # noqa: E731
    res, _ = await run(tmp_path, 14, series_fn, ScriptedLLM(), 10, settings={"max_hold_hours": 1},
                       funding=funding)
    series = make_series(14, series_fn, funding)
    close_at = {c.time + 300: c.close for c in series.c5m}
    with db(res) as s:
        assert s.query(Trade).filter_by(account="AI").count() == 0
        t = s.query(Trade).filter_by(account="T1").one()
        assert t.category == "T1" and t.side == "LONG" and START < t.filled_ts < START + 8 * H
        settles = [(ts, r) for ts, r in funding
                   if t.filled_ts <= ts and ts + 5 <= (t.closed_ts or res.ended_ts)]
        assert [ts for ts, _ in settles] == [START + 8 * H]
        expected = sum(r * t.qty * close_at[ts] for ts, r in settles)
        assert t.funding_usdt == pytest.approx(expected)
        done = json.loads(s.get(BotState, "funding_settled_ts").value)
        assert done == START + 8 * H
    assert_fake_clock(res)


async def test_live_mysql_untouched(tmp_path, monkeypatch):
    urls = []
    real = bot.db.create_engine

    def guarded(url, **kw):
        urls.append(str(url))
        if not str(url).startswith("sqlite"):
            raise AssertionError(f"database non-SQLite dipakai: {url}")
        return real(url, **kw)

    async def no_network(*a, **kw):
        raise AssertionError("replay tidak boleh memanggil jaringan (Telegram/LLM asli)")

    live = env(database_url="mysql+pymysql://bot:x@203.0.113.1:3306/bot", telegram_bot_token="t",
               telegram_chat_id="1")
    monkeypatch.setattr(bot.db, "create_engine", guarded)
    monkeypatch.setattr("bot.config.get_env", lambda: live)
    monkeypatch.setattr(httpx.AsyncClient, "post", no_network)
    res, _ = await run(tmp_path, 8, flat, ScriptedLLM(entry=long_at(2.5, 5.0, once=True)), 3, e=live,
                       settings={"max_hold_hours": 2})
    assert res.stopped is None
    assert urls and all(u.startswith("sqlite") for u in urls)
    with db(res) as s:
        assert s.query(Trade).filter_by(account="AI").count() == 1


async def test_max_calls_in_background_emergency_stops_at_that_tick(tmp_path):
    # panggilan ke-2 = EMERGENCY_NEAR_SL (task latar AIRunner yang menelan exception) di ~1.8 jam;
    # replay harus berhenti di tick itu, bukan baru di jam tutup berikutnya
    llm = ScriptedLLM(entry=long_at(1.0, 3.0, once=True))
    res, _ = await run(tmp_path, 10, slow_drop, llm, 5, max_calls=1)
    assert res.stopped == "max_calls" and res.calls == 1
    assert llm.count("MANAGE") == 0
    assert START + H < res.ended_ts < START + 2 * H
    with db(res) as s:
        assert s.query(Trade).filter_by(account="AI").one().status == "OPEN"
    assert_fake_clock(res)


async def test_counterfactual_resolved_for_close_now_near_window_end(tmp_path):
    # PM menutup posisi (CLOSE_NOW) di jam ke-2; jendela berakhir di jam ke-3 saat semua flat, tetapi
    # deadline posisi (jam 1 + 4 jam) jauh setelah end: hold_r tetap dihitung dari sisa data yang dimuat
    llm = ScriptedLLM(entry=long_at(2.5, 5.0, once=True),
                      manage=lambda ctx, status: {"action": "CLOSE_NOW", "reason": "uji"})
    res, _ = await run(tmp_path, 10, flat, llm, 3, settings={"max_hold_hours": 4})
    with db(res) as s:
        t = s.query(Trade).filter_by(account="AI").one()
        assert t.exit_reason == "AI_CLOSE" and t.deadline_ts > START + 3 * H
        cf = s.get(Counterfactual, t.id)
        assert cf.first_action == "CLOSE_NOW" and cf.resolved and cf.hold_r is not None
        assert cf.actual_r == pytest.approx(t.r_multiple)
    assert res.ended_ts < START + 3 * H + 300 and res.open_at_stop == {"AI": 0, "T1": 0}


async def test_t1_trade_open_at_cap_is_flagged(tmp_path):
    res, _ = await run(tmp_path, 10, lambda dt: BASE + wiggle(dt, 60) + dt / H * 700, ScriptedLLM(), 4,
                       settings={"max_hold_hours": 1})
    assert res.stopped is None
    assert res.open_at_stop == {"AI": 0, "T1": 1}
    with db(res) as s:
        assert s.query(Trade).filter_by(account="T1", status="OPEN").count() == 1


async def test_series_ending_with_open_trade_stops_data_end(tmp_path):
    llm = ScriptedLLM(entry=long_at(2.5, 5.0, once=True))
    res, _ = await run(tmp_path, 4, flat, llm, 3)  # data berhenti 1 jam setelah end, batas waktu 25 jam
    assert res.stopped == "data_end"
    assert res.open_at_stop["AI"] == 1
    assert_fake_clock(res)


async def test_trend_filter_skip_logs_no_trade_without_llm(tmp_path, monkeypatch):
    monkeypatch.setattr("bot.market.context.trend_filter",
                        lambda *a: {"trend_4h": "FLAT", "trend_1d": "UP", "allowed": None})
    llm = ScriptedLLM(entry=long_at(1.0, 2.0, once=True))
    res, counting = await run(tmp_path, 12, lambda dt: BASE + wiggle(dt, 100), llm, 6)
    assert [k for k, _ in llm.prompts if k == "ENTRY"] == []
    with db(res) as s:
        rows = s.query(AIDecision).filter_by(model="trend-filter").all()
        assert rows and all(r.action == "NO_TRADE" and r.prompt_tokens == 0 for r in rows)
        assert s.query(Trade).filter_by(account="AI").count() == 0


def spike_after(dt: int) -> float:
    """Dua jam biasa, lalu naik 4.000 dalam 30 menit dan bertahan."""
    return BASE + wiggle(dt, 300) + 4000 * min(1.0, max(0, dt - 2 * H) / 1800)


async def test_breakout_path_asks_once_per_spike(tmp_path):
    llm = ScriptedLLM()
    res, _ = await run(tmp_path, 10, spike_after, llm, 5,
                       settings={"breakout_enabled": True, "trend_entry_enabled": False})
    assert [u.splitlines()[0] for k, u in llm.prompts if k == "ENTRY"] == ["Mode: BREAKOUT"]
    with db(res) as s:
        d = s.query(AIDecision).one()
        assert (d.role, d.trigger, d.status) == ("BREAKOUT", "BREAKOUT", "NO_ACTION")
        assert (d.ts - 5) % 900 == 0 and START + 2 * H < d.ts <= START + 2 * H + 1805
    assert_fake_clock(res)


async def test_breakout_off_by_default_keeps_same_prompts(tmp_path):
    off, on = ScriptedLLM(), ScriptedLLM()
    await run(tmp_path / "a", 10, spike_after, off, 5)
    await run(tmp_path / "b", 10, spike_after, on, 5, settings={"breakout_enabled": True})
    assert not any("BREAKOUT" in u for _, u in off.prompts)
    assert [p for p in on.prompts if "Mode: BREAKOUT" not in p[1]] == off.prompts and len(on.prompts) == len(off.prompts) + 1


async def test_new_breakout_trade_is_not_managed_at_its_own_boundary(tmp_path):
    """Live: langkah 5m (+5 detik) mendahului langkah 15m (+8 detik), jadi volume lonjakan tidak memicu
    Position Manager untuk posisi yang baru dibuka oleh lonjakan itu sendiri."""
    series = make_series(10, spike_after)
    series.c5m = [replace(c, volume=100.0) if START + 2 * H <= c.time < START + 3 * H else c for c in series.c5m]
    llm = ScriptedLLM(entry=long_at(2.0, 6.0))
    res = await run_window(W("uji", START, START + 4 * H), series, Mask.none(), CountingLLM(llm, None),
                           {"llm_model": "m", "breakout_enabled": True, "trend_entry_enabled": False},
                           tmp_path / "uji.db", env())
    with db(res) as s:
        t = s.query(Trade).filter_by(account="AI").first()
        assert t.category == "BREAKOUT"
        assert s.query(AIDecision).filter(AIDecision.role == "MANAGE", AIDecision.ts <= t.filled_ts).count() == 0
