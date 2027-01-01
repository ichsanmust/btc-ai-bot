"""Mulai bersama: satu tombol menutup semua posisi, mengosongkan rencana, lalu memulai periode dan versi baru."""
import asyncio

import pytest

from bot.broker import PaperBroker
from bot.daily_brake import load_day_state
from bot.engine.t1_baseline import Arm
from bot.models import Account, PaperPeriod, PlanScenario, Trade
from bot.planner_versions import current, results
from bot.settings_store import PeriodBlocked, get_state, set_state
from tests.test_ai_runner import PRICE
from tests.test_planner import LONG, plan
from tests.test_planner_runner import T0, Rig
from tests.test_runner import FEES, order


@pytest.fixture
def rig(session_factory, monkeypatch):
    return Rig(session_factory, monkeypatch)


def account(rig, name):
    with rig.sf() as s:
        return s.get(Account, name).balance


async def test_everything_starts_together(rig):
    rig.ag.answers.append(plan(LONG))
    await rig.price(PRICE + 100, T0 + 1)
    await rig.step(T0 + 8)
    ai = rig.r.ai_broker.open(order(), "FIRST", 24, T0 + 20, price=PRICE)
    limit = rig.r.t1_broker.open(order(order_type="LIMIT"), "T1", 168, T0 + 20)
    rig.r.t1._set_arm(Arm(PRICE + 9000, PRICE - 9000, 800.0, T0))
    with rig.sf() as s:
        set_state(s, "pending_reentry", {"trade_id": 1, "used": False})
        s.add(Trade(period_id=1, account="AIP", category="PLAN", side="LONG", order_type="MARKET", status="CLOSED",
                    entry_price=1, sl_initial=1, sl_current=1, tp_initial=1, trail_active=False, qty=1, qty_open=0,
                    leverage=1, liq_price=0, risk_usdt=10, max_hold_hours=1, created_ts=T0 - 50, closed_ts=T0 - 20,
                    fees_usdt=0, funding_usdt=0, realized_pnl_usdt=-10, r_multiple=-1.0, partial_done=False, ai_reason=""))
        s.commit()
    out = rig.r.start_period(T0 + 30, PRICE + 200)
    assert out["id"] == 2 and out["versions"] == {"AIP": 2}
    assert [(x["account"], x["kind"]) for x in out["ended"]] == [("AI", "PERIOD_END"), ("T1", "CANCELLED")]
    with rig.sf() as s:
        t = s.get(Trade, ai.id)
        assert (t.status, t.exit_reason, t.period_id) == ("CLOSED", "PERIOD_END", 1)
        assert t.exit_price == pytest.approx((PRICE + 200) * (1 - FEES.slippage_pct / 100)) and t.r_multiple != 0
        assert s.get(Trade, limit.id).status == "CANCELLED"
        assert {a.balance for a in s.query(Account)} == {1000.0}
        assert [x.state for x in s.query(PlanScenario)] == ["DROPPED"]
        assert get_state(s, "pending_reentry") is None and results(s) == (0, 0.0)
        for name in ("AI", "AIP", "SPK"):  # yang ditutup tombol ini tidak ikut dihitung batas harian periode baru
            d = load_day_state(s, name, T0 + 31)
            assert (d.entries, d.losing_streak, d.realized_pnl_usdt) == (0, 0, 0.0)
    assert rig.planner.scenarios == [] and rig.planner._fresh and rig.r.t1.armed() is not None


async def test_version_stays_when_it_has_no_trade(rig):
    out = rig.r.start_period(T0 + 30, None)
    assert out["versions"] == {} and out["ended"] == []
    with rig.sf() as s:
        assert current(s)[0] == 1


async def test_a_trade_ended_by_the_button_belongs_to_the_old_version(rig):
    rig.broker.open(order(), "PLAN", 24, T0 + 30, price=PRICE)
    assert rig.r.start_period(T0 + 30, PRICE)["versions"] == {"AIP": 2}
    with rig.sf() as s:
        assert results(s) == (0, 0.0)


async def test_no_price_changes_nothing(rig):
    t = rig.r.ai_broker.open(order(), "FIRST", 24, T0, price=PRICE)
    with pytest.raises(PeriodBlocked):
        rig.r.start_period(T0 + 30, None)
    assert rig.r.ai_broker.active_trade().id == t.id


async def test_a_failure_halfway_changes_nothing(rig, monkeypatch):
    rig.ag.answers.append(plan(LONG))
    await rig.price(PRICE + 100, T0 + 1)
    await rig.step(T0 + 8)
    t = rig.r.ai_broker.open(order(), "FIRST", 24, T0 + 9, price=PRICE)
    t1 = rig.r.t1_broker.open(order(), "T1", 24, T0 + 9, price=PRICE)
    before = account(rig, "AI")
    real = PaperBroker.finish

    def boom(self, *a):
        if self.account == "T1":
            raise RuntimeError("db")
        return real(self, *a)
    monkeypatch.setattr(PaperBroker, "finish", boom)
    with pytest.raises(RuntimeError):
        rig.r.start_period(T0 + 30, PRICE)
    with rig.sf() as s:
        assert {s.get(Trade, x.id).status for x in (t, t1)} == {"OPEN"} and s.query(PaperPeriod).count() == 1
        assert [x.state for x in s.query(PlanScenario)] == ["WAITING"]
    assert account(rig, "AI") == before and len(rig.planner.scenarios) == 1


async def test_a_plan_asked_before_the_button_is_thrown_away(rig):
    rig.ag.gate = gate = asyncio.Event()
    rig.ag.answers.append(plan(LONG))
    await rig.price(PRICE + 100, T0 + 1)
    task = asyncio.create_task(rig.planner._locked(rig.planner._plan("PLAN_HOUR", PRICE, T0 + 8)))
    for _ in range(20):
        await asyncio.sleep(0)
    assert rig.ag.calls
    rig.r.start_period(T0 + 20, PRICE)
    gate.set()
    for i in range(20):
        await asyncio.sleep(0)
        await rig.price(PRICE, T0 + 21 + i)
    await asyncio.wait_for(task, 1)
    assert rig.planner.scenarios == [] and rig.states() == []
    assert rig.ag.marks[1] == ("REJECTED", "period_started")


async def test_unchecked_prices_hold_the_button(rig):
    """SL yang tersentuh di masa yang belum diperiksa tidak boleh tercatat sebagai PERIOD_END."""
    t = rig.r.ai_broker.open(order(), "FIRST", 24, T0, price=PRICE)
    rig.r._blind_from = T0 + 5
    with pytest.raises(PeriodBlocked, match="terlewat"):
        rig.r.start_period(T0 + 30, PRICE)
    assert rig.r.ai_broker.active_trade().id == t.id
    rig.r._blind_from = None
    assert rig.r.start_period(T0 + 30, PRICE)["id"] == 2


async def test_lonjakan_is_part_of_the_common_start(rig):
    rig.broker.open(order(), "PLAN", 24, T0 + 30, price=PRICE)
    t = rig.spk.open(order(), "SPIKE", 72, T0 + 30, price=PRICE, trail=True)
    out = rig.r.start_period(T0 + 60, PRICE + 200)
    assert out["versions"] == {"AIP": 2, "SPK": 2} and [x["account"] for x in out["ended"]] == ["AIP", "SPK"]
    with rig.sf() as s:
        assert s.get(Trade, t.id).exit_reason == "PERIOD_END" and s.get(Account, "SPK").balance == 1000.0
        assert results(s, "SPK") == (0, 0.0)
