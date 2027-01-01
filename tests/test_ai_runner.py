import asyncio
import json
import math

import pytest

from bot.ai.schemas import EntryDecision, ManageDecision
from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.engine import ai_runner as ai_runner_module
from bot.engine.ai_runner import AIRunner
from bot.guard_text import format_number
from bot.market.types import Candle
from bot.models import Counterfactual, Trade, TradeEvent
from bot.settings_store import get_state, save_settings
from tests.conftest import NOW

T0 = NOW + 3 * 3600  # 00:40 WIB: the whole test fits in one WIB day
PRICE = 100_000.0
ATR = 500.0


def long_entry(entry=PRICE, sl=99_300.0, tp=101_400.0):
    return EntryDecision(action="LONG", entry=entry, stop_loss=sl, take_profit=tp, reason="tren naik")


def state(runner, key):
    with runner.session_factory() as s:
        return get_state(s, key)


def manage(action, **kw):
    return ManageDecision(action=action, reason="uji", **kw)


class FakeAgent:
    """Entry Agent stand-in: scheduled answers (None = failed call), records calls and marks."""

    def __init__(self):
        self.answers: list = []
        self.calls: list[dict] = []
        self.marks: dict[int, tuple[str, str | None]] = {}
        self.details: dict[int, dict | None] = {}
        self.consecutive_failures = 0
        self.gate: asyncio.Event | None = None  # set -> decide() waits for it (LLM call in flight)

    async def decide(self, *args, **kw):
        self.calls.append(kw)
        if self.gate is not None:
            await self.gate.wait()
        d = self.answers.pop(0) if self.answers else None
        self.consecutive_failures = self.consecutive_failures + 1 if d is None else 0
        return d, len(self.calls)

    def mark(self, decision_id, status, guard_reason=None, guard_detail=None):
        self.marks[decision_id] = (status, guard_reason)
        self.details[decision_id] = guard_detail


    def record_no_data(self, role, trigger, reason, ts, trade_id=None):
        self.no_data = getattr(self, "no_data", []) + [(role, trigger, trade_id)]


class FakePM(FakeAgent):
    async def decide(self, *args, **kw):
        self.calls.append(kw)
        if self.gate is not None:
            await self.gate.wait()
        d = self.answers.pop(0) if self.answers else manage("HOLD")
        if d is None:
            self.consecutive_failures += 1
            d = manage("HOLD")
        else:
            self.consecutive_failures = 0
        return d, 1000 + len(self.calls)


class FakeMarket:
    mmr = 0.004

    def __init__(self):
        self.atr = ATR
        self.trend = {"trend_4h": "UP", "trend_1d": "UP", "allowed": "LONG"}

    async def context(self, now):
        return {"now": now, "trend_filter": dict(self.trend)}

    def atr1h(self):
        return self.atr


class RecNotifier:
    def __init__(self):
        self.sent: list[str] = []
        self.closed = False

    async def close(self):
        self.closed = True

    def configure(self, token, chat_id):
        self.configured = (token, chat_id)

    async def send(self, text):
        self.sent.append(text)


class RecHub:
    def __init__(self):
        self.msgs: list[tuple[str, dict]] = []

    def publish(self, type, data):
        self.msgs.append((type, data))


@pytest.fixture
def rig(session_factory):
    broker = PaperBroker("AI", session_factory, FeeConfig(0.02, 0.0, 0.02))
    ea, pm = FakeAgent(), FakePM()
    notifier, hub, market = RecNotifier(), RecHub(), FakeMarket()
    env = Env(_env_file=None, liq_buffer_pct=0.2)
    with session_factory() as s:
        save_settings(s, {"llm_model": "model-aktif"})
    runner = AIRunner(session_factory, broker, ea, pm, notifier, hub, market, env)
    return runner, broker, ea, pm, notifier, hub, market


async def until(cond):
    for _ in range(100):
        if cond():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


async def tick(runner, price, now):
    await runner.on_tick(price, now)
    await runner.drain()


async def open_long(runner, ea, now=T0, price=PRICE):
    ea.answers.append(long_entry(entry=price, sl=price - 700, tp=price + 1400))
    await runner.on_hour_close(now, price)
    t = runner.broker.active_trade()
    assert t is not None and t.status == "OPEN"
    return t


async def test_hour_close_opens_first_entry(rig, session_factory):
    runner, broker, ea, pm, notifier, hub, market = rig
    with session_factory() as s:
        save_settings(s, {"llm_model": "set-model"})
    ea.answers.append(long_entry())
    await runner.on_hour_close(T0, PRICE)
    call = ea.calls[-1]
    assert (call["mode"], call["trigger"], call["model"]) == ("ENTRY", "HOUR_CLOSE", "set-model")
    assert set(call["status"]) == {"equity", "entries_today", "losing_streak", "realized_today_usdt",
                                   "last_trades", "risk_rules", "daily_brake"}
    assert call["status"]["daily_brake"] == {"active": False, "max_entries_per_day": 5,
                                             "max_losing_streak": 3, "max_daily_loss_pct": 5.0}
    t = broker.active_trade()
    assert (t.category, t.side, t.order_type, t.status) == ("FIRST", "LONG", "MARKET", "OPEN")
    assert t.entry_decision_id == 1 and ea.marks[1] == ("ACCEPTED", None)
    assert any(m.startswith("AI LONG #") and ": order market " in m for m in notifier.sent)
    assert any(m.startswith("AI LONG #") and ": terisi market di " in m for m in notifier.sent)
    assert pm.calls == []


async def test_ai_reads_a_stop_that_closed_in_profit_as_a_win(rig, session_factory):
    """Trade #42 kena SL yang sudah digeser, +1,47R, lalu AI menulis bahwa trade itu rugi."""
    runner = rig[0]
    base = dict(period_id=1, account="AI", category="FIRST", side="SHORT", order_type="MARKET", status="CLOSED",
                entry_price=PRICE, fill_price=PRICE, sl_initial=PRICE + 100, sl_current=PRICE + 100,
                tp_initial=PRICE - 200, qty=1.0, qty_open=0.0, leverage=1, liq_price=0.0, risk_usdt=10.0,
                max_hold_hours=24, created_ts=T0 - 900, filled_ts=T0 - 900)
    with session_factory() as s:
        s.add_all([Trade(**base, closed_ts=T0 - n, r_multiple=r, realized_pnl_usdt=10 * (r or 0), exit_reason=why)
                   for n, r, why in ((1, 1.47, "SL"), (2, -1.07, "SL"), (3, 0.0, "SL"), (4, None, "SL"), (5, 1.7, "TP"))])
        s.commit()
    last = runner._status(T0, "FIRST")["last_trades"]
    assert [x["exit_reason"] for x in last] == ["SL untung", "SL", "SL", "SL", "TP"]
    with session_factory() as s:  # data trade dan Daily Brake tetap memakai kode aslinya
        assert s.query(Trade).filter(Trade.exit_reason == "SL").count() == 4


async def test_bot_disabled_skips_entry_but_manages(rig, session_factory):
    runner, broker, ea, pm, *_ = rig
    await open_long(runner, ea)
    with session_factory() as s:
        save_settings(s, {"bot_enabled": False})
    await runner.on_hour_close(T0 + 3600, PRICE)
    assert len(pm.calls) == 1 and pm.calls[0]["trigger"] == "HOUR_CLOSE"
    assert pm.calls[0]["model"] == "model-aktif"
    broker.close(broker.active_trade().id, PRICE, T0 + 3700)
    await runner.on_hour_close(T0 + 7200, PRICE)
    assert len(ea.calls) == 1 and broker.active_trade() is None


async def test_guard_rejection_logged_and_notified(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    ea.answers.append(long_entry(sl=PRICE - 100))  # 0.2x ATR
    await runner.on_hour_close(T0, PRICE)
    assert broker.active_trade() is None
    assert ea.marks[1] == ("REJECTED", "sl_too_close")
    assert any(m.startswith("AI LONG: entry ") and "ditolak Risk Guard" in m and "arak SL" in m for m in notifier.sent)

    market.atr = math.nan
    ea.answers.append(long_entry())
    await runner.on_hour_close(T0 + 3600, PRICE)
    assert broker.active_trade() is None and ea.marks[2][0] == "REJECTED"


async def test_brakes_block_after_three_losses(rig):
    runner, broker, ea, pm, notifier, *_ = rig
    for i in range(3):
        t = await open_long(runner, ea, now=T0 + i * 3600)
        broker.close(t.id, PRICE - 300, T0 + i * 3600 + 60)
    await runner.on_hour_close(T0 + 3 * 3600, PRICE)
    await runner.on_hour_close(T0 + 4 * 3600, PRICE)
    assert len(ea.calls) == 3 and broker.active_trade() is None
    brakes = [m for m in notifier.sent if "Daily Brake" in m]
    assert len(brakes) == 1 and "Rugi berturut 3/3" in brakes[0]
    assert state(runner, "brakes_notified")["reasons"] == ["losing_streak"]
    # The PM sees the brake as active, with the code and the live limit.
    db = runner._status(T0 + 4 * 3600, "FLIP")["daily_brake"]
    assert db["active"] is True and db["reason"] == "losing_streak" and db["max_losing_streak"] == 3


async def test_failed_market_data_is_recorded_and_announced(rig):
    runner, broker, ea, pm, notifier, _, market = rig
    good = market.context

    async def down(now):
        raise RuntimeError("MEXC down")

    market.context = down
    for h in (0, 1):
        with pytest.raises(RuntimeError):
            await runner.on_hour_close(T0 + h * 3600, PRICE)
    assert ea.no_data == [("ENTRY", "HOUR_CLOSE", None)] * 2 and ea.calls == []
    assert [m for m in notifier.sent if "data pasar" in m] == [
        "Error: data pasar gagal diambil, cek AI dilewati"]  # sekali per gangguan
    market.context = good
    await runner.on_hour_close(T0 + 2 * 3600, PRICE)
    assert notifier.sent[-1] == "Data pasar pulih, cek AI jalan lagi"


async def test_failed_market_data_while_managing(rig):
    runner, broker, ea, pm, notifier, _, market = rig
    t = await open_long(runner, ea)

    async def down(now):
        raise RuntimeError("MEXC down")

    market.context = down
    with pytest.raises(RuntimeError):
        await runner.on_hour_close(T0 + 3600, PRICE)
    assert pm.no_data == [("MANAGE", "HOUR_CLOSE", t.id)] and pm.calls == []


def spike_candles(now):
    base = [Candle(now - (21 - i) * 300, PRICE, PRICE, PRICE, PRICE, 10.0) for i in range(20)]
    return base + [Candle(now - 300, PRICE, PRICE, PRICE, PRICE, 100.0)]


async def test_tighten_bep_zone_rejected_on_routine_allowed_on_emergency(rig):
    runner, broker, ea, pm, notifier, *_ = rig
    t = await open_long(runner, ea)
    pm.answers += [manage("TIGHTEN_SL", new_stop_loss=100_100), manage("TIGHTEN_SL", new_stop_loss=100_100)]
    await runner.on_hour_close(T0 + 3600, 100_800)
    assert pm.marks[1001] == ("REJECTED", "bep_zone")
    assert broker.active_trade().sl_current == t.sl_current
    assert any(m.startswith("AI LONG #") and ": perketat SL ke " in m and "ditolak Risk Guard" in m and "mengunci" in m for m in notifier.sent)

    await runner.on_5m_close(spike_candles(T0 + 3900), T0 + 3900, 100_800)
    assert pm.calls[-1]["trigger"] == "EMERGENCY_VOLUME"
    assert pm.marks[1002] == ("ACCEPTED", None)
    assert broker.active_trade().sl_current == 100_100


async def test_tighten_too_close_is_moved_to_the_minimum_distance(rig, session_factory):
    """Trade #31: the price moved while the AI answered, so its SL was 9 USDT too close and the profit was not locked."""
    runner, broker, ea, pm, notifier, *_ = rig
    t = await open_long(runner, ea)
    pm.answers.append(manage("TIGHTEN_SL", new_stop_loss=100_860))
    await runner.on_hour_close(T0 + 3600, 101_000)  # jarak 140, minimal 150
    assert pm.marks[1001] == ("ACCEPTED", None) and broker.active_trade().sl_current == 100_850
    with session_factory() as s:
        ev = s.query(TradeEvent).filter_by(trade_id=t.id, kind="SL_MOVED").one()
        assert json.loads(ev.detail) == {"old": t.sl_current, "new": 100_850, "asked": 100_860}
    sent = [m for m in notifier.sent if "SL diperketat" in m]
    assert len(sent) == 1 and "SL diperketat ke 100,850 (AI meminta 100,860, terlalu dekat dengan harga)" in sent[0]


async def test_release_tp_locks_one_r_and_trailing_moves_on_hour_close(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    t = await open_long(runner, ea)
    risk = t.fill_price - t.sl_initial
    pm.answers.append(manage("RELEASE_TP"))
    await runner.on_hour_close(T0 + 3600, 101_200)
    t = broker.active_trade()
    assert t.tp is None and t.trail_active and t.sl_current == pytest.approx(t.fill_price + risk)
    assert any("TP dilepas" in m for m in notifier.sent)

    await runner.on_tick(102_000, T0 + 3700)
    market.atr = math.nan
    await runner.on_hour_close(T0 + 7200, 102_000)
    assert broker.active_trade().sl_current == pytest.approx(t.fill_price + risk)  # skipped
    market.atr = ATR
    await runner.on_hour_close(T0 + 10_800, 102_000)
    assert broker.active_trade().sl_current == pytest.approx(102_000 - 1.5 * ATR)
    assert any(d.get("actor") == "Trailing Stop" for k, d in hub.msgs if k == "activity")

    await runner.on_tick(101_200, T0 + 10_900)
    assert broker.active_trade() is None
    assert state(runner, "pending_reentry") is None


async def test_stop_hunt_triggers_single_reentry(rig):
    runner, broker, ea, pm, notifier, *_ = rig
    t = await open_long(runner, ea)
    await runner.on_tick(99_250, T0 + 600)  # through SL 99_300
    assert broker.active_trade() is None
    pr = state(runner, "pending_reentry")
    assert pr == {"trade_id": t.id, "side": "LONG", "sl_price": 99_300, "ts": T0 + 600, "used": False}
    assert any("kena SL" in m and "Saldo: " in m for m in notifier.sent)

    await tick(runner, 99_280, T0 + 700)  # still below SL: no stop hunt
    assert len(ea.calls) == 1
    ea.answers.append(long_entry(entry=99_400, sl=98_700, tp=100_800))
    await tick(runner, 99_400, T0 + 800)
    call = ea.calls[-1]
    assert (call["mode"], call["trigger"]) == ("REENTRY", "STOP_HUNT")
    assert call["sl_event"]["sl_price"] == 99_300
    re = broker.active_trade()
    assert (re.category, re.side) == ("REENTRY", "LONG")
    assert state(runner, "pending_reentry")["used"] is True

    broker.close(re.id, 99_400, T0 + 900)
    await tick(runner, 99_500, T0 + 1000)
    assert len(ea.calls) == 2


async def test_emergency_min_gap_15_minutes(rig):
    runner, broker, ea, pm, *_ = rig
    await open_long(runner, ea)
    await tick(runner, 100_000, T0 + 10)
    assert pm.calls == []
    await tick(runner, 99_400, T0 + 20)  # near SL (and adverse move)
    assert len(pm.calls) == 1 and pm.calls[0]["trigger"].startswith("EMERGENCY")
    await tick(runner, 99_400, T0 + 300)
    assert len(pm.calls) == 1
    await runner.on_hour_close(T0 + 600, 99_400)  # routine call is not gated
    assert len(pm.calls) == 2 and pm.calls[1]["trigger"] == "HOUR_CLOSE"
    await tick(runner, 99_400, T0 + 20 + 899)
    assert len(pm.calls) == 2
    await tick(runner, 99_400, T0 + 20 + 900)
    assert len(pm.calls) == 3


async def test_adverse_move_uses_only_last_15_minutes(rig):
    runner, broker, ea, pm, *_ = rig
    await open_long(runner, ea)
    await tick(runner, 101_000, T0 + 10)
    await tick(runner, 100_400, T0 + 20 + 900)  # 600 below a 15-min-old high: pruned
    assert pm.calls == []


async def test_counterfactual_row_created_on_first_action(rig, session_factory):
    runner, broker, ea, pm, *_ = rig
    t = await open_long(runner, ea)
    pm.answers += [manage("HOLD"), manage("PARTIAL_CLOSE"), manage("PARTIAL_CLOSE"),
                   manage("TIGHTEN_SL", new_stop_loss=100_400)]
    await runner.on_hour_close(T0 + 3600, 100_500)
    with session_factory() as s:
        assert s.get(Counterfactual, t.id) is None
    await runner.on_hour_close(T0 + 7200, 100_500)
    await runner.on_hour_close(T0 + 10_800, 100_500)
    assert pm.marks[1003] == ("REJECTED", "partial_done")
    await runner.on_hour_close(T0 + 14_400, 101_200)
    assert pm.marks[1004] == ("ACCEPTED", None)
    with session_factory() as s:
        rows = s.query(Counterfactual).all()
        assert [(r.trade_id, r.first_action, r.first_action_ts) for r in rows] == \
            [(t.id, "PARTIAL_CLOSE", T0 + 7200)]


async def test_events_published_to_hub(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    t = await open_long(runner, ea)
    positions = [d for k, d in hub.msgs if k == "position"]
    assert positions[-1]["account"] == "AI" and positions[-1]["trade"]["id"] == t.id
    actors = {d["actor"] for k, d in hub.msgs if k == "activity"}
    assert {"Entry Agent", "Paper Broker"} <= actors
    hub.msgs.clear()
    await runner.on_tick(99_250, T0 + 600)
    acts = [d for k, d in hub.msgs if k == "activity"]
    assert any("kena SL" in d["text"] and d["trade_id"] == t.id for d in acts)
    assert ("position", {"account": "AI", "trade": None}) in hub.msgs


async def test_error_notified_once_when_failures_reach_three(rig):
    runner, broker, ea, pm, notifier, *_ = rig
    for i in range(5):
        ea.answers.append(None)
        await runner.on_hour_close(T0 + i * 3600, PRICE)
    errors = [m for m in notifier.sent if m.startswith("Error: ")]
    assert len(errors) == 1 and "Entry Agent" in errors[0]


async def test_trade_closed_during_decision_is_rejected(rig, session_factory):
    runner, broker, ea, pm, notifier, *_ = rig
    t = await open_long(runner, ea)
    pm.gate = asyncio.Event()
    pm.answers.append(manage("TIGHTEN_SL", new_stop_loss=100_100))
    hour = asyncio.create_task(runner.on_hour_close(T0 + 3600, 100_600))
    await until(lambda: len(pm.calls) == 1)
    await runner.on_tick(99_250, T0 + 3601)  # SL while the LLM call is in flight
    assert broker.active_trade() is None
    pm.gate.set()
    await hour
    assert pm.marks[1001] == ("REJECTED", "trade_closed")
    assert not any("\nPosition Manager: " in m for m in notifier.sent)
    with session_factory() as s:
        assert s.get(Counterfactual, t.id) is None


async def test_on_tick_does_not_wait_for_emergency_decision(rig, session_factory):
    runner, broker, ea, pm, *_ = rig
    t = await open_long(runner, ea)
    pm.gate = asyncio.Event()
    await runner.on_tick(99_400, T0 + 20)  # dispatches an emergency decision
    await until(lambda: len(pm.calls) == 1)
    assert not pm.gate.is_set()
    await runner.on_tick(99_250, T0 + 30)  # SL still handled while the decision is pending
    with session_factory() as s:
        assert s.get(Trade, t.id).exit_reason == "SL"
    pm.gate.set()
    await runner.drain()
    assert len(pm.calls) == 1


async def test_market_entry_fills_at_latest_tick_price(rig):
    runner, broker, ea, *_ = rig
    ea.gate = asyncio.Event()
    ea.answers.append(long_entry())
    hour = asyncio.create_task(runner.on_hour_close(T0, PRICE))
    await until(lambda: len(ea.calls) == 1)
    await runner.on_tick(PRICE + 30, T0 + 5)
    ea.gate.set()
    await hour
    t = broker.active_trade()
    assert t.order_type == "MARKET"
    assert t.fill_price == pytest.approx((PRICE + 30) * 1.0002)


async def test_new_first_entry_uses_pending_reentry(rig, session_factory):
    runner, broker, ea, *_ = rig
    await open_long(runner, ea)
    await tick(runner, 99_250, T0 + 600)
    assert state(runner, "pending_reentry")["used"] is False
    with session_factory() as s:
        save_settings(s, {"sl_cooldown_minutes": 0})
    ea.answers.append(long_entry(entry=99_250, sl=98_550, tp=100_650))
    await runner.on_hour_close(T0 + 3600, 99_250)
    assert broker.active_trade().category == "FIRST"
    assert state(runner, "pending_reentry")["used"] is True


async def test_sl_cooldown_blocks_first_not_reentry(rig):
    runner, broker, ea, pm, notifier, *_ = rig
    await open_long(runner, ea)
    await tick(runner, 99_250, T0 + 600)
    await runner.on_hour_close(T0 + 3600, 99_250)  # 50 min after SL
    assert len(ea.calls) == 1
    assert any("Daily Brake" in m and "Cooldown setelah SL" in m for m in notifier.sent)
    await tick(runner, 99_400, T0 + 3700)
    assert len(ea.calls) == 2 and ea.calls[-1]["mode"] == "REENTRY"


async def test_broker_mutation_happens_before_notification_await(rig, session_factory):
    runner, broker, ea, pm, notifier, *_ = rig
    t = await open_long(runner, ea)
    orig = notifier.send

    async def send_with_sl_tick(text):  # an SL tick lands during the Telegram await
        await orig(text)
        if "\nPosition Manager: " in text:
            await runner.on_tick(99_250, T0 + 3601)

    notifier.send = send_with_sl_tick
    pm.answers.append(manage("CLOSE_NOW"))
    await runner.on_hour_close(T0 + 3600, 100_600)
    assert pm.marks[1001] == ("ACCEPTED", None)
    with session_factory() as s:
        assert s.get(Trade, t.id).exit_reason == "AI_CLOSE"
        assert s.get(Counterfactual, t.id).first_action == "CLOSE_NOW"


async def test_release_tp_notice_survives_sl_during_notification(rig, session_factory):
    runner, broker, ea, pm, notifier, hub, market = rig
    t = await open_long(runner, ea)
    orig = notifier.send

    async def send_with_trail_tick(text):  # the locked SL is hit during the Telegram await
        await orig(text)
        if "\nPosition Manager: " in text:
            await runner.on_tick(100_500, T0 + 3601)

    notifier.send = send_with_trail_tick
    pm.answers.append(manage("RELEASE_TP"))
    await runner.on_hour_close(T0 + 3600, 101_200)
    lock = t.fill_price + (t.fill_price - t.sl_initial)
    assert any(f"trailing aktif, SL {format_number(lock)}" in m for m in notifier.sent)
    assert pm.marks[1001] == ("ACCEPTED", None)
    with session_factory() as s:
        assert s.get(Trade, t.id).exit_reason == "TRAIL"
    assert any(k == "activity" and d["text"].startswith("TP_RELEASED") for k, d in hub.msgs)
    assert ("position", {"account": "AI", "trade": None}) in hub.msgs


async def test_status_carries_live_risk_rules(rig, session_factory):
    runner, broker, ea, pm, notifier, hub, market = rig
    with session_factory() as s:
        save_settings(s, {"min_rr": 2.5})
    await runner.on_hour_close(T0, PRICE)
    assert ea.calls[-1]["status"]["risk_rules"] == {
        "min_rr": 2.5, "target_rr_min": 2.7, "atr14_1h": ATR, "sl_dist_min": 0.5 * ATR, "sl_dist_max": 3 * ATR,
        "market_band": 0.1 * ATR, "tighten_min_dist": 0.3 * ATR}
    market.atr = float("nan")
    assert runner._status(T0, "FIRST")["risk_rules"] == {
        "min_rr": 2.5, "target_rr_min": 2.7, "atr14_1h": None, "sl_dist_min": None, "sl_dist_max": None,
        "market_band": None, "tighten_min_dist": None}


async def test_position_carries_routine_tighten_sl_range(rig):
    from bot.risk_guard import check_tighten_sl

    runner, broker, ea, pm, notifier, hub, market = rig
    t = await open_long(runner, ea)  # fill ~100_000, sl_initial 99_500 (risk 500), ATR 500
    # Too early (price 100_100 -> +0.2R): no valid routine tighten SL exists
    assert runner._position(t, 100_100, T0 + 60)["routine_tighten_sl_range"] is None
    risk = t.fill_price - t.sl_initial
    # Below +1R open profit: routine tighten not allowed yet
    assert runner._position(t, t.fill_price + 0.9 * risk, T0 + 60)["routine_tighten_sl_range"] is None
    # +1.2R and up: both endpoints must pass routine check_tighten_sl; near end locks just over +0.5R
    for r in (1.0, 1.2, 2.0):
        price = t.fill_price + r * risk
        lo, hi = runner._position(t, price, T0 + 60)["routine_tighten_sl_range"]
        assert lo <= hi
        if r == 1.2:
            assert lo == round(t.fill_price + 0.51 * risk, 1)
        for sl in (lo, hi):
            assert check_tighten_sl(t.side, t.fill_price, t.sl_initial, t.sl_current, sl, price, ATR,
                                    emergency=False) is None
    # Verify SHORT symmetry as well
    t.side, t.fill_price, t.sl_initial, t.sl_current = "SHORT", 100_000.0, 100_500.0, 100_500.0
    assert runner._position(t, 99_900, T0 + 60)["routine_tighten_sl_range"] is None
    assert runner._position(t, 99_550, T0 + 60)["routine_tighten_sl_range"] is None  # +0.9R
    assert runner._position(t, 99_400, T0 + 60)["routine_tighten_sl_range"][1] == round(100_000 - 0.51 * 500, 1)
    slo, shi = runner._position(t, 99_400, T0 + 60)["routine_tighten_sl_range"]
    assert slo <= shi
    assert check_tighten_sl("SHORT", 100_000.0, 100_500.0, 100_500.0, slo, 99_400, ATR, emergency=False) is None
    assert check_tighten_sl("SHORT", 100_000.0, 100_500.0, 100_500.0, shi, 99_400, ATR, emergency=False) is None


# ---- guard detail flows to mark, Telegram formatters and activity ------------------------------------
@pytest.fixture
def rec_fmt(monkeypatch):
    import bot.engine.ai_runner as mod

    calls = {"rejected": [], "brakes": []}

    def fake_rejected(decision, reason, trade_id=None, detail=None, side=None):
        calls["rejected"].append((reason, trade_id, detail))
        return f"REJ {reason}"

    def fake_brakes(reason, detail=None):
        calls["brakes"].append((reason, detail))
        return f"Daily Brake ({reason})"

    monkeypatch.setattr(mod, "fmt_rejected", fake_rejected)
    monkeypatch.setattr(mod, "fmt_brakes", fake_brakes)
    monkeypatch.setattr(mod, "activity", lambda *a, guard_reason=None, guard_detail=None, **kw: {
        "text": a[1], "guard_reason": guard_reason, "guard_detail": guard_detail})
    return calls


async def test_entry_rejection_passes_detail(rig, rec_fmt):
    runner, broker, ea, pm, notifier, hub, market = rig
    ea.answers.append(long_entry(sl=99_300.0, tp=100_500.0))  # risk 700, reward 500
    await runner.on_hour_close(T0, PRICE)
    assert broker.active_trade() is None and ea.marks[1] == ("REJECTED", "rr_too_low")
    d = ea.details[1]
    assert d["rr"] == pytest.approx(500 / 700) and d["tp_needed"] == pytest.approx(101_050)
    assert d["order_type"] == "MARKET" and d["side"] == "LONG"
    assert rec_fmt["rejected"] == [("rr_too_low", None, d)]
    acts = [m for t, m in hub.msgs if t == "activity" and m["guard_reason"] == "rr_too_low"]
    assert len(acts) == 1 and acts[0]["guard_detail"] == d


async def test_brake_notice_passes_detail(rig, rec_fmt):
    runner, broker, ea, pm, notifier, *_ = rig
    for i in range(3):
        t = await open_long(runner, ea, now=T0 + i * 3600)
        broker.close(t.id, PRICE - 300, T0 + i * 3600 + 60)
    await runner.on_hour_close(T0 + 3 * 3600, PRICE)
    assert rec_fmt["brakes"] == [("losing_streak", {"streak": 3, "max": 3})]


async def test_tighten_rejection_passes_detail(rig, rec_fmt):
    runner, broker, ea, pm, notifier, hub, market = rig
    t = await open_long(runner, ea)
    pm.answers.append(manage("TIGHTEN_SL", new_stop_loss=100_100))
    await runner.on_hour_close(T0 + 3600, 100_800)
    assert pm.marks[1001] == ("REJECTED", "bep_zone")
    lock_r = (100_100 - t.fill_price) / (t.fill_price - t.sl_initial)
    assert pm.details[1001] == {"lock_r": pytest.approx(lock_r), "min_r": 0.5}
    assert rec_fmt["rejected"] == [("bep_zone", t.id, pm.details[1001])]


async def test_trade_closed_rejection_has_no_detail(rig, rec_fmt):
    runner, broker, ea, pm, notifier, *_ = rig
    t = await open_long(runner, ea)
    pm.gate = asyncio.Event()
    pm.answers.append(manage("TIGHTEN_SL", new_stop_loss=100_100))
    hour = asyncio.create_task(runner.on_hour_close(T0 + 3600, 100_600))
    await until(lambda: len(pm.calls) == 1)
    await runner.on_tick(99_250, T0 + 3601)
    pm.gate.set()
    await hour
    assert pm.marks[1001] == ("REJECTED", "trade_closed") and pm.details[1001] is None
    assert rec_fmt["rejected"] == [("trade_closed", t.id, None)]


FLAT = {"trend_4h": "FLAT", "trend_1d": "UP", "allowed": None}


class SkipRec:
    def __init__(self, ea):
        self.rows = []
        ea.record_skip = lambda mode, trigger, reason, ts: self.rows.append((mode, trigger, reason, ts)) or 900 + len(self.rows)


def acts(hub):
    return [d for t, d in hub.msgs if t == "activity"]


async def test_entry_skipped_when_trend_not_aligned(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    rec = SkipRec(ea)
    market.trend = dict(FLAT)
    await runner.on_hour_close(T0, PRICE)
    assert ea.calls == [] and broker.active_trade() is None
    assert len(rec.rows) == 1
    mode, trigger, reason, ts = rec.rows[0]
    assert (mode, trigger, ts) == ("ENTRY", "HOUR_CLOSE", T0)
    assert "4h FLAT" in reason and "1d UP" in reason


async def test_skip_activity_only_on_change(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    rec = SkipRec(ea)
    market.trend = dict(FLAT)
    for i in range(3):
        await runner.on_hour_close(T0 + i * 3600, PRICE)
    assert len(rec.rows) == 3
    assert len([a for a in acts(hub) if "Filter tren" in str(a)]) == 1
    market.trend = {"trend_4h": "UP", "trend_1d": "UP", "allowed": "LONG"}
    ea.answers.append(EntryDecision(action="NO_TRADE", reason="tunggu level"))
    await runner.on_hour_close(T0 + 3 * 3600, PRICE)
    assert len(ea.calls) == 1
    market.trend = dict(FLAT)
    await runner.on_hour_close(T0 + 4 * 3600, PRICE)
    assert len([a for a in acts(hub) if "Filter tren" in str(a)]) == 2


async def test_brake_checked_before_trend_filter(rig, session_factory):
    runner, broker, ea, pm, notifier, hub, market = rig
    rec = SkipRec(ea)
    with session_factory() as s:
        save_settings(s, {"max_entries_per_day": 1})
    ea.answers.append(long_entry())
    await runner.on_hour_close(T0, PRICE)
    broker.close(broker.active_trade().id, PRICE, T0 + 60)
    assert broker.active_trade() is None
    market.trend = dict(FLAT)
    await runner.on_hour_close(T0 + 3600, PRICE)
    assert rec.rows == []


async def test_opposite_direction_rejected(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    ea.answers.append(EntryDecision(action="SHORT", entry=PRICE, stop_loss=100_700.0, take_profit=98_600.0,
                                    reason="balik"))
    await runner.on_hour_close(T0, PRICE)
    assert broker.active_trade() is None
    assert ea.marks[1] == ("REJECTED", "trend_mismatch")
    assert ea.details[1] == {"action": "SHORT", "allowed": "LONG", "trend_4h": "UP", "trend_1d": "UP"}


async def test_allowed_direction_opens(rig):
    runner, broker, ea, pm, notifier, hub, market = rig
    ea.answers.append(long_entry())
    await runner.on_hour_close(T0, PRICE)
    assert broker.active_trade() is not None and ea.marks[1] == ("ACCEPTED", None)


# ---- pencatat proses (halaman Proses) ----------------------------------------------------------
def stages(runner):
    run = runner.trace.snapshot()["runs"]["AI"]
    assert run["ended_ts"] is not None
    return {k: v["state"] for k, v in run["stages"].items()}


def stage_text(runner, sid):
    return runner.trace.snapshot()["runs"]["AI"]["stages"][sid]["text"]


async def test_trace_entry_opened(rig):
    runner, broker, ea, *_ = rig
    await open_long(runner, ea)
    assert stages(runner) == {"brake": "pass", "data": "pass", "trend": "pass", "entry": "pass", "guard": "pass",
                              "manage": "skip"}
    kinds = [e["kind"] for e in runner.trace.snapshot()["events"]]
    assert "ai" in kinds and "order" in kinds


async def test_trace_no_trade(rig):
    runner, broker, ea, *_ = rig
    ea.answers.append(EntryDecision(action="NO_TRADE", reason="sepi"))
    await runner.on_hour_close(T0, PRICE)
    assert stages(runner)["entry"] == "stop" and stage_text(runner, "entry") == "NO_TRADE"
    assert stages(runner)["guard"] == "skip"


async def test_trace_failed_answer(rig):
    runner, broker, ea, pm, *_ = rig
    ea.answers.append(None)
    await runner.on_hour_close(T0, PRICE)
    assert stages(runner)["entry"] == "stop" and stage_text(runner, "entry") == "AI gagal menjawab"
    await open_long(runner, ea, now=T0 + 3600)
    pm.answers.append(None)
    await runner.on_hour_close(T0 + 7200, PRICE)
    assert stages(runner)["manage"] == "stop" and stage_text(runner, "manage") == "AI gagal menjawab"


async def test_trace_trend_and_brake_block(rig, session_factory):
    runner, broker, ea, pm, notifier, hub, market = rig
    SkipRec(ea)
    market.trend = {"trend_4h": "UP", "trend_1d": "DOWN", "allowed": None}
    for i in range(2):  # aktivitas hanya sekali, tetapi kejadian tercatat di setiap pengecekan
        await runner.on_hour_close(T0 + i * 3600, PRICE)
    assert stages(runner)["trend"] == "stop" and stages(runner)["entry"] == "skip" and ea.calls == []
    assert len(runner.trace.snapshot()["events"]) == 2
    with session_factory() as s:
        save_settings(s, {"max_entries_per_day": 1})
    market.trend = {"trend_4h": "UP", "trend_1d": "UP", "allowed": "LONG"}
    t = await open_long(runner, ea, now=T0 + 7200)
    broker.close(t.id, PRICE, T0 + 7300)
    await runner.on_hour_close(T0 + 10800, PRICE)
    assert stages(runner)["brake"] == "stop" and stages(runner)["data"] == "skip"
    assert "1/1" in stage_text(runner, "brake")


async def test_trace_guard_rejection(rig):
    runner, broker, ea, *_ = rig
    ea.answers.append(long_entry(sl=PRICE - 100))
    await runner.on_hour_close(T0, PRICE)
    assert stages(runner)["guard"] == "stop"
    assert stage_text(runner, "guard").startswith("Jarak SL")
    ea.answers.append(EntryDecision(action="SHORT", entry=PRICE, stop_loss=PRICE + 700, take_profit=PRICE - 1400,
                                    reason="x"))
    await runner.on_hour_close(T0 + 3600, PRICE)
    assert stages(runner)["guard"] == "stop" and "filter tren" in stage_text(runner, "guard")


async def test_trace_manage(rig):
    runner, broker, ea, pm, *_ = rig
    await open_long(runner, ea)
    await runner.on_hour_close(T0 + 3600, PRICE)
    assert stages(runner) == {"brake": "skip", "data": "pass", "trend": "skip", "entry": "skip", "guard": "skip",
                              "manage": "pass"}
    assert stage_text(runner, "manage") == "HOLD"
    pm.answers.append(manage("TIGHTEN_SL", new_stop_loss=PRICE - 650))
    await runner.on_hour_close(T0 + 7200, PRICE)
    assert stages(runner)["manage"] == "pass" and stages(runner)["guard"] == "stop"
    pm.answers.append(manage("CLOSE_NOW"))
    await runner.on_hour_close(T0 + 10800, PRICE)
    assert stages(runner)["guard"] == "pass"


async def test_trace_context_failure_stops_data_stage(rig):
    runner, broker, ea, pm, notifier, hub, market = rig

    async def boom(now):
        raise RuntimeError("x")
    market.context = boom
    with pytest.raises(RuntimeError):
        await runner.on_hour_close(T0, PRICE)
    assert stages(runner)["data"] == "stop"


async def test_broken_trace_does_not_stop_entry(rig):
    runner, broker, ea, pm, *_ = rig

    class Broken:
        def __getattr__(self, name):
            def boom(*a):
                raise RuntimeError("trace rusak")
            return boom
    runner.trace = Broken()
    await open_long(runner, ea)
    pm.answers.append(manage("CLOSE_NOW"))
    await runner.on_hour_close(T0 + 3600, PRICE)
    assert broker.active_trade() is None


def test_guard_text_never_raises(monkeypatch):
    monkeypatch.setattr(ai_runner_module, "guard_lines", lambda *a: [])
    assert ai_runner_module._guard_text("rr_too_low", None) == "rr_too_low"


async def test_prices_from_before_the_fill_do_not_call_the_position_manager(rig):
    runner, broker, ea, pm, *_ = rig
    ea.answers.append(long_entry(entry=99_600.0, sl=99_000.0, tp=101_000.0))
    await runner.on_hour_close(T0, PRICE)
    assert broker.active_trade().status == "PENDING"
    await runner.on_tick(100_200, T0 + 60)
    await runner.on_tick(99_590, T0 + 120)  # terisi: turun 610 (> 1x ATR) dari harga sebelum posisi ada
    await runner.drain()
    assert broker.active_trade().status == "OPEN" and pm.calls == []
    await runner.on_tick(100_000, T0 + 180)
    await runner.on_tick(99_450, T0 + 240)  # turun 550 sejak terisi
    await runner.drain()
    assert [c["trigger"] for c in pm.calls] == ["EMERGENCY_MOVE"]


async def test_volume_check_at_the_hour_is_left_to_the_hourly_check(rig):
    runner, broker, ea, pm, *_ = rig
    await open_long(runner, ea)
    hour = (T0 // 3600 + 2) * 3600
    await runner.on_5m_close(spike_candles(hour), hour + 5, 100_100)
    assert pm.calls == []
    await runner.on_5m_close(spike_candles(hour + 300), hour + 305, 100_100)
    assert [c["trigger"] for c in pm.calls] == ["EMERGENCY_VOLUME"]


async def test_says_when_the_ai_answers_again(rig):
    runner, broker, ea, pm, notifier, *_ = rig
    back = lambda: [m for m in notifier.sent if "menjawab lagi" in m]  # noqa: E731
    no = EntryDecision(action="NO_TRADE", reason="sepi")
    ea.answers += [None, no, None, None, None, None, no, no]
    for i in range(6):
        await runner.on_hour_close(T0 + 3600 * i, PRICE)
    assert back() == []
    await runner.on_hour_close(T0 + 3600 * 6, PRICE)
    await runner.on_hour_close(T0 + 3600 * 7, PRICE)
    assert back() == ["Entry Agent menjawab lagi"]


async def test_manual_close_reports_and_starts_no_reentry(rig):
    runner, broker, ea, pm, notifier, hub, _ = rig
    t = await open_long(runner, ea)
    await runner.close_manual(t.id, 99_500.0, T0 + 60)
    assert broker.active_trade() is None and state(runner, "pending_reentry") is None
    assert any("ditutup manual" in m for m in notifier.sent)
    assert hub.msgs and any(k == "position" and d["trade"] is None for k, d in hub.msgs)


async def test_manual_close_while_the_ai_answers_is_final(rig):
    runner, broker, ea, pm, *_ = rig
    t = await open_long(runner, ea)
    pm.gate = asyncio.Event()
    pm.answers.append(manage("TIGHTEN_SL", new_stop_loss=100_100))
    task = asyncio.create_task(runner.on_hour_close(T0 + 3600, 100_800))
    await until(lambda: pm.calls)
    await runner.close_manual(t.id, 100_800.0, T0 + 3601)
    pm.gate.set()
    await task
    assert broker.active_trade() is None and pm.marks[1001] == ("REJECTED", "trade_closed")


async def test_manual_cancel_reports(rig):
    runner, broker, ea, pm, notifier, *_ = rig
    ea.answers.append(long_entry(entry=99_600.0, sl=99_000.0, tp=101_000.0))
    await runner.on_hour_close(T0, PRICE)
    await runner.cancel_manual(broker.active_trade().id, T0 + 60)
    assert broker.active_trade() is None and any("dibatalkan" in m for m in notifier.sent)


async def test_stop_loss_in_profit_prepares_no_reentry(rig):
    runner, broker, ea, *_ = rig
    t = await open_long(runner, ea)
    broker.set_sl(t.id, 100_500.0, T0 + 60, "Position Manager")
    await runner.on_tick(100_450, T0 + 120)
    assert broker.active_trade() is None and state(runner, "pending_reentry") is None


async def test_volume_only_calls_the_ai_when_it_goes_against_the_position(rig):
    runner, broker, ea, pm, *_ = rig
    await open_long(runner, ea)
    now = T0 + 3900
    *base, last = spike_candles(now)
    await runner.on_5m_close([*base, Candle(last.time, PRICE, PRICE + 200, PRICE, PRICE + 200, 100.0)], now, PRICE + 200)
    assert pm.calls == []
    await runner.on_5m_close([*base, Candle(last.time, PRICE, PRICE, PRICE - 200, PRICE - 200, 100.0)], now, PRICE - 200)
    assert [c["trigger"] for c in pm.calls] == ["EMERGENCY_VOLUME"]


async def test_manual_close_is_not_scored_as_the_position_managers_result(rig):
    from bot.performance import performance_summary, resolve_counterfactuals
    runner, broker, ea, *_ = rig
    t = await open_long(runner, ea)
    runner._counterfactual(t.id, "TIGHTEN_SL", T0 + 60)
    await runner.close_manual(t.id, 99_600.0, T0 + 120)

    async def candles(a, b):
        return [Candle(T0 + 300, 100_000, 102_000, 100_000, 102_000, 1)]
    with runner.session_factory() as s:
        await resolve_counterfactuals(s, candles, broker.fees, T0 + 7200)
        assert performance_summary(s, None)["manage_vs_hold"]["total"]["trades"] == 0


async def test_original_stop_after_a_partial_close_still_prepares_a_reentry(rig):
    runner, broker, ea, *_ = rig
    t = await open_long(runner, ea)
    risk = t.fill_price - t.sl_initial
    broker.partial_close(t.id, t.fill_price + 1.6 * risk, T0 + 60)  # total akhirnya untung, tetapi SL asli kena
    await runner.on_tick(t.sl_initial - 1, T0 + 120)
    assert state(runner, "pending_reentry")["trade_id"] == t.id


async def test_stop_just_beyond_entry_prepares_no_reentry(rig):
    runner, broker, ea, *_ = rig
    t = await open_long(runner, ea)
    broker.set_sl(t.id, t.fill_price + 10, T0 + 60, "Position Manager")  # rugi tipis hanya karena fee
    await runner.on_tick(t.fill_price + 9, T0 + 120)
    assert state(runner, "pending_reentry") is None
