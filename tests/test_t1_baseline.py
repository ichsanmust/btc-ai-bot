import pytest

from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.engine.t1_baseline import T1_PARAMS, Arm, T1Baseline, t1_arm
from bot.market.indicators import atr_simple
from bot.market.types import Candle
from bot.models import Trade
from bot.settings_store import get_state
from tests.conftest import NOW

H4 = 4 * 3600


def c4h(n=60, base=100_000.0):
    """n 4h candles: highs rise by 10 per candle, constant range 200 -> every TR is 200 or 210.
    The 60th closes at NOW."""
    return [Candle(NOW + (i - 60) * H4, base + i * 10, base + i * 10 + 100, base + i * 10 - 100, base + i * 10, 1.0)
            for i in range(n)]


class RecNotifier:
    def __init__(self):
        self.sent: list[str] = []

    async def send(self, text):
        self.sent.append(text)


class RecHub:
    def __init__(self):
        self.msgs: list[tuple[str, dict]] = []

    def publish(self, type, data):
        self.msgs.append((type, data))

    def last_position(self):
        return [d for t, d in self.msgs if t == "position"][-1]


@pytest.fixture
def rig(session_factory):
    broker = PaperBroker("T1", session_factory, FeeConfig(0.02, 0.0, 0.02))
    notifier, hub = RecNotifier(), RecHub()
    env = Env(_env_file=None, liq_buffer_pct=0.2)
    t1 = T1Baseline(session_factory, broker, notifier, hub, lambda: 0.004, env)
    return t1, broker, notifier, hub


def test_t1_params():
    assert T1_PARAMS == {"channel": 55, "sl_atr": 2.0, "tp_r": 5.0, "max_hours": 168}


def test_t1_arm_levels():
    c = c4h()
    arm = t1_arm(c)
    k = len(c) - 1
    assert arm.hi == max(x.high for x in c[k - 54:k + 1])
    assert arm.lo == min(x.low for x in c[k - 54:k + 1])
    assert arm.risk == pytest.approx(2.0 * atr_simple(c)[k])
    assert arm.sig_ts == c[k].time
    assert t1_arm(c4h(55)) is None


def test_t1_arm_none_without_atr(monkeypatch):
    monkeypatch.setattr("bot.engine.t1_baseline.atr_simple", lambda c: [None] * len(c))
    assert t1_arm(c4h()) is None


async def test_t1_long_fill_sets_sl_tp_from_fill(rig):
    t1, broker, notifier, hub = rig
    c = c4h()
    t1.on_4h_close(c, NOW)
    arm = t1.armed()
    await t1.on_tick(arm.hi - 1, NOW + 1)
    assert broker.active_trade() is None and t1.armed() is not None
    await t1.on_tick(arm.hi + 5, NOW + 2)
    t = broker.active_trade()
    assert t.status == "OPEN" and t.side == "LONG" and t.category == "T1" and t.max_hold_hours == 168
    assert t.entry_price == arm.hi + 5
    assert t.sl_initial == pytest.approx(arm.hi + 5 - arm.risk)
    assert t.tp_initial == pytest.approx(arm.hi + 5 + 5 * arm.risk)
    assert t.risk_usdt == pytest.approx(10.0)  # 1% of 1000, no Daily Brake
    assert t1.armed() is None and get_state(t1.session_factory(), "t1_arm") is None
    assert any("terisi" in m for m in notifier.sent)
    assert hub.last_position()["account"] == "T1" and hub.last_position()["trade"]["id"] == t.id
    assert any(ty == "activity" and d["actor"] == "T1 Baseline" for ty, d in hub.msgs)


async def test_t1_short_fill(rig):
    t1, broker, _, _ = rig
    t1.on_4h_close(c4h(), NOW)
    arm = t1.armed()
    await t1.on_tick(arm.lo - 5, NOW + 2)
    t = broker.active_trade()
    assert t.side == "SHORT"
    assert t.sl_initial == pytest.approx(arm.lo - 5 + arm.risk)
    assert t.tp_initial == pytest.approx(arm.lo - 5 - 5 * arm.risk)


async def test_t1_rearm_only_on_4h_close(rig):
    t1, broker, _, _ = rig
    c = c4h()
    t1.on_4h_close(c, NOW)
    first = t1.armed()
    await t1.on_tick(first.hi + 1, NOW + 1)
    assert t1.armed() is None
    await t1.on_tick(first.hi - 10_000, NOW + 2)  # SL hit, flat again
    assert broker.active_trade() is None and t1.armed() is None
    await t1.on_tick(first.hi + 1000, NOW + 3)  # no re-fill without a new 4h close
    assert broker.active_trade() is None
    t1.on_4h_close(c4h(61), NOW + H4)
    assert t1.armed() is not None
    # With a position open the 4h close clears the arm instead of re-arming.
    await t1.on_tick(t1.armed().hi + 1, NOW + H4 + 1)
    assert broker.active_trade() is not None
    t1.on_4h_close(c4h(62), NOW + 2 * H4)
    assert t1.armed() is None


async def test_t1_exit_runs_before_fill_check_and_notifies(rig):
    t1, broker, notifier, hub = rig
    t1.on_4h_close(c4h(), NOW)
    arm = t1.armed()
    await t1.on_tick(arm.hi + 1, NOW + 1)
    t = broker.active_trade()
    await t1.on_tick(t.sl_current - 1, NOW + 2)
    assert broker.active_trade() is None
    assert any(m.startswith("T1 LONG #") and ": kena " in m and "Saldo: " in m for m in notifier.sent)
    assert hub.last_position() == {"account": "T1", "trade": None}


def test_t1_armed_survives_restart(rig, session_factory):
    t1, broker, notifier, hub = rig
    t1.on_4h_close(c4h(), NOW)
    again = T1Baseline(session_factory, broker, notifier, hub, lambda: 0.004, Env(_env_file=None))
    assert again.armed() == t1.armed() and isinstance(again.armed(), Arm)


def test_t1_replay_candle_fills_at_gap_open_and_skips_both_sides(rig):
    t1, broker, _, _ = rig
    t1.on_4h_close(c4h(), NOW)
    arm = t1.armed()
    both = Candle(NOW + 60, arm.lo + 1, arm.hi + 1, arm.lo - 1, arm.hi, 1.0)
    assert t1.replay_candle(both) == [] and broker.active_trade() is None and t1.armed() is not None
    gap = Candle(NOW + 120, arm.hi + 50, arm.hi + 80, arm.hi + 40, arm.hi + 60, 1.0)
    t1.replay_candle(gap)
    t = broker.active_trade()
    assert t.side == "LONG" and t.entry_price == arm.hi + 50 and t.filled_ts == NOW + 120
    assert t1.armed() is None


def test_t1_replay_candle_applies_exits_to_open_trade(rig, session_factory):
    t1, broker, _, _ = rig
    t1.on_4h_close(c4h(), NOW)
    arm = t1.armed()
    t1.replay_candle(Candle(NOW + 60, arm.hi, arm.hi + 10, arm.hi - 5, arm.hi + 5, 1.0))
    t = broker.active_trade()
    ev = t1.replay_candle(Candle(NOW + 120, arm.hi, arm.hi, t.sl_current - 10, arm.hi, 1.0))
    assert [e.kind for e in ev] == ["SL"] and broker.active_trade() is None
    with session_factory() as s:
        assert s.get(Trade, t.id).status == "CLOSED"


async def test_t1_tick_without_event_does_not_publish(rig):
    t1, broker, notifier, hub = rig
    t1.on_4h_close(c4h(), NOW)
    arm = t1.armed()
    await t1.on_tick(arm.hi - 1, NOW + 1)  # flat, no breakout
    assert [t for t, _ in hub.msgs if t == "position"] == []
    await t1.on_tick(arm.hi + 5, NOW + 2)  # fill -> publish
    assert hub.last_position()["trade"]["id"] == broker.active_trade().id
    n = len(hub.msgs)
    await t1.on_tick(arm.hi + 6, NOW + 3)  # open, nothing happens
    assert len(hub.msgs) == n


@pytest.fixture
def rig_long(session_factory):
    broker = PaperBroker("T1L", session_factory, FeeConfig(0.02, 0.0, 0.02))
    notifier, hub = RecNotifier(), RecHub()
    env = Env(_env_file=None, liq_buffer_pct=0.2)
    t1l = T1Baseline(session_factory, broker, notifier, hub, lambda: 0.004, env, long_only=True)
    return t1l, broker, notifier, hub


async def test_t1_long_ignores_lower_break_and_keeps_arm(rig_long, session_factory):
    t1l, broker, _, hub = rig_long
    t1l.on_4h_close(c4h(), NOW)
    arm = t1l.armed()
    assert get_state(session_factory(), "t1l_arm") is not None
    assert get_state(session_factory(), "t1_arm") is None  # T1 biasa tidak tersentuh
    await t1l.on_tick(arm.lo - 5, NOW + 1)
    assert broker.active_trade() is None and t1l.armed() == arm
    await t1l.on_tick(arm.hi + 5, NOW + 2)
    t = broker.active_trade()
    assert t.account == "T1L" and t.category == "T1L" and t.side == "LONG" and t.risk_usdt == pytest.approx(10.0)
    assert hub.last_position()["account"] == "T1L"
    assert any(ty == "activity" and d["actor"] == "T1-LONG" for ty, d in hub.msgs)


def test_t1_long_replay_candle_fills_long_even_if_low_also_breaks(rig_long):
    t1l, broker, _, _ = rig_long
    t1l.on_4h_close(c4h(), NOW)
    arm = t1l.armed()
    t1l.replay_candle(Candle(NOW + 60, arm.lo - 10, arm.lo - 10, arm.lo - 50, arm.lo - 20, 1))
    assert broker.active_trade() is None
    t1l.replay_candle(Candle(NOW + 120, arm.hi - 10, arm.hi + 30, arm.lo - 50, arm.hi, 1))
    t = broker.active_trade()
    assert t is not None and t.side == "LONG"
