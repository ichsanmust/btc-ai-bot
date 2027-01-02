"""BotRunner dengan AI Perencana: jadwal 15 menit, celah harga, pemulihan, dan akun lain yang tidak terganggu."""
import asyncio

import pytest

from bot.broker import PaperBroker
from bot.config import Env
from bot.engine import runner as runner_mod
from bot.engine.follow import FollowRunner
from bot.engine.planner import PlannerRunner
from bot.market.types import Candle, Funding
from bot.models import Account, EquitySnapshot, PlanScenario, Trade
from bot.settings_store import get_state, save_settings, set_state
from tests.test_ai_runner import FakeAgent, FakePM, RecHub, RecNotifier, manage, until
from tests.test_planner import LONG, PlanMarket, plan
from tests.test_runner import FEES, PRICE, RecAI, STEP, flat, make_runner, order, reload, set_last_tick, spike_feed, wait_synced

T0 = 1_797_008_400  # pergantian jam
Q = 900


class Rig:
    def __init__(self, sf, monkeypatch, ai=None, spike_on=False):
        self.sf, self.t = sf, T0
        monkeypatch.setattr(runner_mod, "_now", lambda: self.t)

        async def sleep(s):
            self.t += s
            await asyncio.sleep(0)

        monkeypatch.setattr(runner_mod, "_sleep", sleep)
        with sf() as s:
            save_settings(s, {"planner_enabled": True, "llm_model": "m", "spike_enabled": spike_on})
        self.broker, self.ag, self.pm = PaperBroker("AIP", sf, FEES), FakeAgent(), FakePM()
        self.notifier, self.hub = RecNotifier(), RecHub()
        self.planner = PlannerRunner(sf, self.broker, self.ag, self.pm, self.notifier, self.hub, PlanMarket(),
                                     Env(_env_file=None, liq_buffer_pct=0.2, mmr_fallback=0.004))
        self.spk = PaperBroker("SPK", sf, FEES)
        self.follow = FollowRunner(sf, self.spk, self.notifier, self.hub, self.planner.market, self.planner.env,
                                   planner=self.planner)
        self.r, self.feed, *_ = make_runner(sf, ai=ai, planner=self.planner, planner_broker=self.broker, follow=self.follow,
                                            follow_broker=self.spk)
        self.feed.candles["Min60"] = flat("Min60", T0 - 40 * 3600, T0 + 24 * 3600)
        self.planner.trace = self.follow.trace = self.r.trace

    async def price(self, price, t):
        self.t = max(self.t, t)
        await self.r.on_price(price, t)

    async def step(self, t, price=None):
        """Langkah 15 menit, dengan harga live berikutnya yang ditunggunya."""
        self.t = max(self.t, t)
        task = asyncio.create_task(self.r._planner_step(t))
        for _ in range(20):
            await asyncio.sleep(0)
        if not task.done():
            await self.price(price or self.r.price, max(self.t, t + 1))  # jam bisa sudah maju oleh percobaan ulang
        out = await asyncio.wait_for(task, 1)
        for _ in range(20):
            await asyncio.sleep(0)
            if self.r._tasks:  # jawaban AI menunggu harga live berikutnya
                await self.price(self.r.price, self.t + 1)
        return out

    def states(self):
        with self.sf() as s:
            return [(x.state, x.end_reason) for x in s.query(PlanScenario).order_by(PlanScenario.id)]


@pytest.fixture
def rig(session_factory, monkeypatch):
    return Rig(session_factory, monkeypatch)


async def test_plan_and_entry_through_the_15m_job(rig):
    rig.ag.answers.append(plan(LONG))
    await rig.price(PRICE + 100, T0 + 1)
    assert await rig.step(T0 + 8) is runner_mod.PENDING
    assert len(rig.planner.scenarios) == 1
    for t, p in ((T0 + 40, 99_700.0), (T0 + 90, 99_900.0)):
        await rig.price(p, t)
    for t in range(T0 + 140, T0 + Q, 50):
        await rig.price(100_050.0, t)
    rig.feed.candles["Min15"] = [Candle(T0 - Q, PRICE, PRICE, PRICE, PRICE, 1.0),
                                 Candle(T0, 100_100, 100_100, 99_700, 100_050, 1.0),
                                 Candle(T0 + Q, 100_050, 100_050, 100_050, 100_050, 1.0)]
    await rig.step(T0 + Q + 8)
    t = rig.broker.active_trade()
    assert t is not None and (t.account, t.category) == ("AIP", "PLAN") and len(rig.ag.calls) == 1
    assert rig.r.trace.snapshot()["jobs"]["15m"]["ok"] is True


async def test_switched_off_is_idle(rig):
    with rig.sf() as s:
        save_settings(s, {"planner_enabled": False})
    await rig.price(PRICE, T0 + 1)
    assert await rig.r._planner_step(T0 + 8) is runner_mod.IDLE and rig.ag.calls == []
    rig.r._job_done("15m", True, quiet=True)
    snap = rig.r.trace.snapshot()
    assert snap["jobs"]["15m"]["ok"] is True and snap["events"] == []


async def test_without_a_planner(session_factory):
    r, *_ = make_runner(session_factory)
    assert list(r.ai_engines()) == ["AI"] and await r._planner_step(T0) is runner_mod.IDLE


async def test_price_gap_keeps_scenarios(rig):
    rig.ag.answers.append(plan(LONG))
    await rig.price(PRICE + 100, T0 + 1)
    await rig.step(T0 + 8)
    assert len(rig.planner.scenarios) == 1
    rig.feed.candles["Min1"] = flat("Min1", T0, T0 + 400, PRICE + 100)
    await rig.price(PRICE + 100, T0 + 300)
    await wait_synced(rig.r)
    assert rig.states() == [("WAITING", None)]
    assert rig.planner.gaps == 1 and rig.r.ai.gaps == 1
    for t in range(T0 + 340, T0 + Q + 1, 50):
        await rig.price(PRICE + 100, t)
    await rig.step(T0 + Q + 8)
    assert [c["trigger"] for c in rig.ag.calls] == ["HOUR_CLOSE"]


async def test_price_gap_touch_is_seen_in_the_missed_minutes(rig):
    rig.ag.answers.append(plan(LONG))
    await rig.price(PRICE + 100, T0 + 1)
    await rig.step(T0 + 8)
    rig.feed.candles["Min1"] = flat("Min1", T0, T0 + 400, PRICE + 100)
    rig.feed.candles["Min1"][2] = Candle(T0 + 120, 100_100, 100_100, 99_700, 99_900, 1.0)
    await rig.price(PRICE + 100, T0 + 300)
    await wait_synced(rig.r)
    assert rig.states() == [("ARMED", None)] and rig.planner.scenarios[0].touched_ts == T0 + 179


async def restart(rig, monkeypatch, at, minutes, price=100_050.0, ai=None, price_at=None):
    """The bot stopped after its last price; a new process starts at `at` and gets a live price."""
    rig.t = at
    rig.feed.candles["Min1"] = minutes
    planner = PlannerRunner(rig.sf, rig.broker, rig.ag, rig.pm, rig.notifier, rig.hub, PlanMarket(), rig.planner.env)
    r, feed, *_ = make_runner(rig.sf, ai=ai, planner=planner, planner_broker=rig.broker)
    planner.trace = r.trace
    feed.candles = rig.feed.candles
    monkeypatch.setattr(r.stream, "run", lambda: asyncio.Event().wait(), raising=False)
    monkeypatch.setattr(runner_mod, "JOBS", ())

    async def no_t1(*a, **kw):
        return True

    monkeypatch.setattr(r, "_four_hour_step", no_t1)
    await r.start()
    if price_at is not None:
        rig.t = at = price_at
    for i in range(1, 4):
        await r.on_price(price, at + i)
        for _ in range(20):
            await asyncio.sleep(0)
    await r.stop()
    return planner


async def armed(rig):
    rig.ag.answers.append(plan(LONG))
    await rig.price(PRICE + 100, T0 + 1)
    await rig.step(T0 + 8)
    await rig.price(99_700.0, T0 + 40)
    assert rig.states() == [("ARMED", None)]


async def test_confirmation_during_a_restart_is_caught_up_at_once(rig, monkeypatch):
    await armed(rig)
    set_last_tick(rig.sf, T0 + Q - 5)
    rig.feed.candles["Min15"] = [Candle(T0 - Q, PRICE, PRICE, PRICE, PRICE, 1.0),
                                 Candle(T0, 100_100, 100_100, 99_700, 100_050, 1.0)]
    await restart(rig, monkeypatch, T0 + Q + 20, flat("Min1", T0 + Q - 60, T0 + Q + 20, 100_050.0))
    t = rig.broker.active_trade()
    assert t is not None and t.category == "PLAN" and t.filled_ts < T0 + Q + 30 and rig.states() == [("ENTERED", None)]


@pytest.mark.parametrize("begin,end", [(-3, 9), (3, 10), (3, 4)])
async def test_start_that_runs_across_a_15m_close_still_checks_it(rig, monkeypatch, begin, end):
    await armed(rig)
    set_last_tick(rig.sf, T0 + Q - 20)
    rig.feed.candles["Min15"] = [Candle(T0 - Q, PRICE, PRICE, PRICE, PRICE, 1.0),
                                 Candle(T0, 100_100, 100_100, 99_700, 100_050, 1.0)]
    sync = runner_mod.BotRunner.sync_rules

    def slow(self, now=None):
        rig.t = T0 + Q + end  # start selesai setelah batas 15 menit
        sync(self, now)

    monkeypatch.setattr(runner_mod.BotRunner, "sync_rules", slow)
    await restart(rig, monkeypatch, T0 + Q + begin, flat("Min1", T0 + Q - 60, T0 + Q + begin, 100_050.0))
    t = rig.broker.active_trade()
    assert t is not None and T0 + Q + 8 <= t.filled_ts < T0 + Q + 30


async def test_close_left_unchecked_just_before_the_stop_is_not_entered_late(rig, monkeypatch):
    await armed(rig)
    set_last_tick(rig.sf, T0 + Q + 2)
    rig.ag.answers.append(plan(action="NONE"))
    rig.feed.candles["Min15"] = [Candle(T0, 100_100, 100_100, 99_700, 100_050, 1.0),
                                 Candle(T0 + Q, 100_050, 100_060, 100_040, 100_050, 1.0)]
    await restart(rig, monkeypatch, T0 + 2 * Q + 20, flat("Min1", T0 + 60, T0 + 2 * Q + 20, 100_050.0))
    assert rig.states() == [("DROPPED", "konfirmasi terlewat")] and rig.broker.active_trade() is None


async def test_restart_between_two_checks_changes_nothing(rig, monkeypatch):
    await armed(rig)
    set_last_tick(rig.sf, T0 + 300)
    planner = await restart(rig, monkeypatch, T0 + 320, flat("Min1", T0 + 300, T0 + 320, 99_900.0), 99_900.0)
    assert rig.states() == [("ARMED", None)] and len(planner.scenarios) == 1 and len(rig.ag.calls) == 1


async def test_confirmation_missed_long_ago_is_not_entered(rig, monkeypatch):
    await armed(rig)
    set_last_tick(rig.sf, T0 + 600)
    rig.ag.answers.append(plan(action="NONE"))
    await restart(rig, monkeypatch, T0 + 2 * Q + 20, flat("Min1", T0 + 600, T0 + 2 * Q + 20, 100_050.0))
    assert rig.states() == [("DROPPED", "konfirmasi terlewat")] and rig.broker.active_trade() is None


@pytest.mark.parametrize("minutes", [[], flat("Min1", T0 + 420, T0 + 620, 99_900.0),
                                     flat("Min1", T0 + 300, T0 + 420, 99_900.0)])
async def test_restart_without_every_missed_minute_drops_scenarios(rig, minutes):
    await armed(rig)
    set_last_tick(rig.sf, T0 + 300)
    rig.r._replay_scenarios(minutes, T0 + 300, T0 + 620)
    assert rig.states() == [("DROPPED", "data harga yang terlewat tidak lengkap")]


async def test_added_position_hit_by_sl_while_the_bot_was_down(rig):
    t = rig.broker.open(order(sl=99_000.0, tp=110_000.0), "PLAN", 24, T0 - 7200)
    first = t.fill_price
    rig.broker.add(t.id, 101_000.0, 100_500.0, 5, 80_000.0, T0 - 3600)
    set_last_tick(rig.sf, T0)
    rig.feed.candles["Min1"] = flat("Min1", T0, T0 + 300, 101_000.0) + [
        Candle(T0 + 300, 101_000, 101_000, 100_400, 100_600, 1.0)]
    await rig.r.recover(T0 + 400)
    x = reload(rig.sf, t.id)
    assert (x.status, x.exit_reason, x.qty_open) == ("CLOSED", "SL", 0.0)
    gross = (x.exit_price - first) * t.qty + (x.exit_price - 101_000 * (1 + FEES.slippage_pct / 100)) * t.qty / 2
    assert x.r_multiple == pytest.approx((gross - x.fees_usdt) / t.risk_usdt, abs=1e-6)
    note = [d for ty, d in rig.r.hub.msgs if ty == "activity"]
    assert note[-1]["account"] == "AIP" and "saat bot mati" in note[-1]["text"]


async def test_funding_equity_and_fees_cover_the_account(rig):
    t = rig.broker.open(order(sl=99_000.0, tp=110_000.0), "PLAN", 24, T0)
    rig.r.price = PRICE
    rig.r._settle(Funding(0.001, T0 + 10), PRICE, T0 + 10)
    assert reload(rig.sf, t.id).funding_usdt == pytest.approx(0.001 * PRICE * t.qty)
    await rig.r._equity_step(T0 + 20)
    with rig.sf() as s:
        assert {x.account for x in s.query(EquitySnapshot)} == {"AI", "AIP", "SPK", "T1"}
    rig.r.apply_env_settings({"taker_fee_pct": 0.5})
    assert rig.broker.fees.taker_pct == 0.5


async def test_planner_errors_do_not_reach_other_accounts(rig):
    async def boom(*a):
        raise RuntimeError("x")

    def bang(*a):
        raise RuntimeError("x")

    rig.planner.on_tick = rig.planner.on_hour_trail = boom
    rig.planner.drop_scenarios = bang
    await rig.price(PRICE, T0 + 1)
    rig.feed.candles["Min1"] = flat("Min1", T0, T0 + 400)
    await rig.price(PRICE, T0 + 300)
    await wait_synced(rig.r)
    assert [c[0] for c in rig.r.ai.calls].count("tick") == 2
    task = asyncio.create_task(rig.r._hour_close(T0 + 305))
    for _ in range(20):
        await asyncio.sleep(0)
    await rig.price(PRICE, T0 + 310)
    await asyncio.wait_for(task, 1)
    assert rig.r.ai.calls[-1][0] == "hour"


async def test_a_stuck_ai_account_does_not_hold_the_planner(session_factory, monkeypatch):
    gate = asyncio.Event()

    class Stuck(RecAI):
        async def on_hour_close(self, now, price):
            await gate.wait()

    rig = Rig(session_factory, monkeypatch, ai=Stuck())
    await rig.price(PRICE + 100, T0 + 1)
    hour = asyncio.create_task(rig.r.ai.on_hour_close(T0 + 5, PRICE))
    rig.ag.answers.append(plan(LONG))
    await rig.step(T0 + 8)
    assert len(rig.planner.scenarios) == 1 and not hour.done()
    gate.set()
    await hour


async def test_position_is_still_managed_when_candles_fail(rig):
    rig.broker.open(order(sl=99_000.0, tp=110_000.0), "PLAN", 24, T0)
    await rig.price(PRICE, T0 + 1)
    rig.pm.answers.append(manage("HOLD"))
    await rig.step(T0 + 8)
    assert [c["trigger"] for c in rig.pm.calls] == ["M15_CLOSE"]


async def test_ai_and_planner_may_hold_opposite_positions(rig):
    rig.broker.open(order(sl=99_000.0, tp=110_000.0), "PLAN", 24, T0)
    rig.r.ai_broker.open(order(side="SHORT", sl=101_000.0, tp=97_000.0), "FIRST", 24, T0)
    with rig.sf() as s:
        assert s.query(Trade).filter(Trade.status == "OPEN").count() == 2
        assert s.get(Account, "AIP").balance == s.get(Account, "AI").balance == 1000


@pytest.mark.parametrize("part", ["replay_candle", "changed_ts"])
async def test_broken_planner_recovery_does_not_stop_other_accounts(rig, monkeypatch, part):
    rig.broker.open(order(), "PLAN", 24, T0 - 60)
    ids = [b.open(order(), "FIRST", 24, T0 - 60).id for b in (rig.r.ai_broker, rig.r.t1_broker)]
    set_last_tick(rig.sf, T0)

    def boom(*a):
        raise RuntimeError("x")
    monkeypatch.setattr(rig.broker, part, boom)
    monkeypatch.setattr(rig.planner, "publish_position", boom)
    rig.feed.candles["Min1"] = flat("Min1", T0, T0 + 120) + [Candle(T0 + 120, PRICE, PRICE, 99_400, PRICE, 1.0)]
    await rig.r.recover(T0 + 200)
    assert [reload(rig.sf, i).exit_reason for i in ids] == ["SL", "SL"]
    assert sum("AI Perencana gagal" in m for m in rig.r.notifier.sent) == 1


async def test_late_context_does_not_undo_a_newer_atr(session_factory):
    view = runner_mod.LiveMarketView(None, session_factory)

    def bars(end, size):
        return [Candle(end - (20 - i) * 3600, PRICE, PRICE + size, PRICE, PRICE, 1.0) for i in range(20)]
    view._cache_atr(bars(T0, 700))
    view._cache_atr(bars(T0 - 3600, 20))
    assert view.atr1h() == pytest.approx(700)
    view._cache_atr(bars(T0 + 3600, 300))
    assert view.atr1h() == pytest.approx(300)


async def start_after(rig, monkeypatch, done, begin, price_at=None):
    """A bot whose last finished hourly check was `done` starts at `begin`; returns the hourly checks it ran."""
    with rig.sf() as s:
        save_settings(s, {"planner_enabled": False})
        if done is not None:
            set_state(s, runner_mod.HOUR_CHECKED, done)
    set_last_tick(rig.sf, begin - 20)
    ai = RecAI()
    await restart(rig, monkeypatch, begin, flat("Min1", (begin - 20) // 60 * 60, begin + 1, PRICE), PRICE, ai=ai,
                  price_at=price_at)
    with rig.sf() as s:
        return [c for c in ai.calls if c[0] == "hour"], get_state(s, runner_mod.HOUR_CHECKED)


@pytest.mark.parametrize("begin", [2, 20, 600])
async def test_hour_check_missed_in_a_restart_runs_at_once(rig, monkeypatch, begin):
    calls, done = await start_after(rig, monkeypatch, T0 - 3600, T0 + begin)
    assert len(calls) == 1 and T0 + 5 <= calls[0][1] <= T0 + begin + 10 and done == T0


@pytest.mark.parametrize("done,begin", [(T0, 20), (T0 - 3600, 900), (None, 20)])
async def test_hour_check_is_not_repeated_or_run_late(rig, monkeypatch, done, begin):
    calls, after = await start_after(rig, monkeypatch, done, T0 + begin)
    assert calls == [] and after == done


async def test_hour_check_is_given_up_when_prices_come_back_too_late(rig, monkeypatch):
    calls, _ = await start_after(rig, monkeypatch, T0 - 3600, T0 + 600, price_at=T0 + 640 + 300)
    assert calls == []


async def test_hour_check_cut_off_by_a_stop_counts_as_missed(rig):
    async def broken(now, price):
        raise asyncio.CancelledError

    rig.r.ai.on_hour_close = broken
    with pytest.raises(asyncio.CancelledError):
        await rig.r._hour_close(T0 + 5)
    with rig.sf() as s:
        assert get_state(s, runner_mod.HOUR_CHECKED) is None


async def spin():
    for _ in range(40):
        await asyncio.sleep(0)


def hours(ai):
    return [c for c in ai.calls if c[0] == "hour"]


async def test_checks_wait_for_the_first_price_after_a_start(rig):
    rig.r._price_ts = rig.r._price_at = T0 - 3  # start selesai, harga pertama belum datang
    rig.t = T0 + 5
    hour = asyncio.create_task(rig.r._hour_step(T0 + 5))
    planner = asyncio.create_task(rig.r._planner_step(T0 + 8))
    await spin()
    assert not hour.done() and not planner.done()
    rig.ag.answers.append(plan(LONG))
    for i in range(9, 13):
        await rig.price(PRICE, T0 + i)
        await spin()
    assert await hour is not False and await planner is not False
    assert len(hours(rig.r.ai)) == 1 and len(rig.ag.calls) == 1


async def test_catch_up_held_by_a_price_gap_leaves_the_next_hour_to_its_own_check(rig):
    with rig.sf() as s:
        set_state(s, runner_mod.HOUR_CHECKED, T0 - 3600)
    await rig.price(PRICE, T0 + 20)
    catch_up = asyncio.create_task(rig.r._catch_up_hour(T0 + 20))
    await spin()
    await rig.price(PRICE, T0 + 21)
    await spin()
    rig.t = T0 + 3605
    regular = asyncio.create_task(rig.r._hour_step(rig.t))
    await spin()
    rig.feed.candles["Min1"] = flat("Min1", T0, T0 + 3620, PRICE)
    for i in range(6, 14):
        await rig.price(PRICE, T0 + 3600 + i)
        await spin()
    await asyncio.gather(catch_up, regular)
    await spin()
    assert len(hours(rig.r.ai)) == 1
    with rig.sf() as s:
        assert get_state(s, runner_mod.HOUR_CHECKED) == T0 + 3600


@pytest.mark.parametrize("filled,asked", [(15, 0), (-600, 1)])
async def test_catch_up_does_not_judge_a_position_opened_in_this_hour(rig, filled, asked):
    with rig.sf() as s:
        set_state(s, runner_mod.HOUR_CHECKED, T0 - 3600)
    rig.r.ai_broker.open(order(sl=99_000.0, tp=103_000.0), "FIRST", 24, T0 + filled)
    await rig.price(PRICE, T0 + 25)
    catch_up = asyncio.create_task(rig.r._catch_up_hour(T0 + 25))
    await spin()
    for i in range(26, 32):
        await rig.price(PRICE, T0 + i)
        await spin()
    await catch_up
    assert len(hours(rig.r.ai)) == asked
    with rig.sf() as s:
        assert get_state(s, runner_mod.HOUR_CHECKED) == T0


async def test_report_job_reads_only_and_never_touches_the_account(rig, monkeypatch):
    rig.ag.answers.append(plan(LONG))
    await rig.price(PRICE + 100, T0 + 1)
    await rig.step(T0 + 8)
    seen = []

    async def fake(sf, fetch, funding, fees, mmr, liq, now):
        seen.append((await fetch("Min60", T0 - 7200, now), fees, now))
        return 0
    monkeypatch.setattr(runner_mod, "update_report", fake)
    before = rig.states()
    await rig.r._report_step(T0 + 150)
    assert seen[0][1] is rig.broker.fees and seen[0][2] == T0 + 150 and rig.states() == before


async def test_report_job_without_ai_perencana(session_factory):
    r, *_ = make_runner(session_factory)
    assert await r._report_step(T0) is None


async def test_spike_is_loaded_before_the_15m_close_is_checked(session_factory, monkeypatch):
    rig = Rig(session_factory, monkeypatch)
    order = []

    async def load(now):
        order.append(("spike", now // Q * Q))

    async def close(c15, now, price):
        order.append(("close", now // Q * Q))

    monkeypatch.setattr(rig.r.market, "load_spike", load)
    monkeypatch.setattr(rig.planner, "on_15m_close", close)
    await rig.price(PRICE, T0 + 1)
    await rig.step(T0 + 8)
    assert order == [("spike", T0), ("close", T0)]


async def test_a_stuck_spike_check_does_not_hold_the_15m_close(session_factory, monkeypatch):
    rig = Rig(session_factory, monkeypatch)
    checked = []

    async def stuck(now):
        await asyncio.Event().wait()

    async def close(c15, now, price):
        checked.append(now)

    monkeypatch.setattr(runner_mod, "SPIKE_WAIT_S", 0.01)
    monkeypatch.setattr(rig.r.market, "load_spike", stuck)
    monkeypatch.setattr(rig.planner, "on_15m_close", close)
    await rig.price(PRICE, T0 + 1)
    task = asyncio.create_task(rig.r._planner_step(T0 + 8))
    await asyncio.sleep(0.05)
    await rig.price(PRICE, T0 + 9)
    await asyncio.wait_for(task, 1)
    await asyncio.sleep(0.01)
    assert len(checked) == 1


async def test_spike_entry_end_to_end_with_real_candles(session_factory, monkeypatch):
    """Candle MEXC -> lonjakan -> entry -> trailing 5 menit, lewat jadwal bot yang sebenarnya."""
    rig = Rig(session_factory, monkeypatch, spike_on=True)
    rig.planner.market = rig.follow.market = rig.r.market
    spike_feed(rig.feed, T0, PRICE + 1500)
    await rig.price(PRICE + 1500, T0 + 1)
    await rig.step(T0 + 8)
    t = rig.spk.active_trade()
    assert t.category == "SPIKE" and t.side == "LONG" and rig.broker.active_trade() is None
    assert t.sl_initial == pytest.approx(PRICE + 1500 - 2 * 400)
    for i in range(1, 7):
        await rig.price(PRICE + 1500 + 500 * i, T0 + 9 + 45 * i)
    await rig.r._five_min_step(T0 + 305)
    assert rig.spk.active_trade().sl_current == pytest.approx(PRICE + 4500 - 2 * (t.fill_price - t.sl_initial))


async def test_spike_stop_waits_while_missed_prices_are_unchecked(session_factory, monkeypatch):
    rig = Rig(session_factory, monkeypatch)
    moved = []

    def trail(name, fail=False):
        async def run(now):
            moved.append(name)
            if fail:
                raise RuntimeError("db")
        return run

    monkeypatch.setattr(rig.planner, "on_5m_trail", trail("AIP", fail=True))
    monkeypatch.setattr(rig.follow, "on_5m_trail", trail("SPK"))
    await rig.price(PRICE, T0 + 1)
    rig.r._blind_from = T0
    await rig.r._five_min_step(T0 + 5)
    assert moved == []
    rig.r._blind_from = None
    await rig.r._five_min_step(T0 + 305)
    assert moved == ["AIP", "SPK"]  # gagal di satu akun tidak menahan yang lain


# ---- akun Lonjakan di samping AI Perencana ----------------------------------------------------------
def recorded(rig, monkeypatch, spike_fails=False):
    calls = []

    async def spk(now, price):
        calls.append("SPK")
        if spike_fails:
            raise RuntimeError("db")

    async def aip(c15, now, price):
        calls.append("AIP")
    monkeypatch.setattr(rig.follow, "on_15m_close", spk)
    monkeypatch.setattr(rig.planner, "on_15m_close", aip)
    return calls


@pytest.mark.parametrize("planner_on,spike_on,want", [(True, True, ["SPK", "AIP"]), (False, True, ["SPK"]),
                                                      (True, False, ["AIP"]), (False, False, [])])
async def test_each_switch_runs_its_own_account_and_lonjakan_goes_first(rig, monkeypatch, planner_on, spike_on, want):
    calls = recorded(rig, monkeypatch)
    with rig.sf() as s:
        save_settings(s, {"planner_enabled": planner_on, "spike_enabled": spike_on})
    await rig.price(PRICE, T0 + 1)
    assert await rig.step(T0 + 8) is (runner_mod.PENDING if want else runner_mod.IDLE)
    assert calls == want


async def test_an_open_lonjakan_position_is_checked_while_both_are_off(rig, monkeypatch):
    calls = recorded(rig, monkeypatch)
    with rig.sf() as s:
        save_settings(s, {"planner_enabled": False})
    rig.spk.open(order(), "SPIKE", 72, T0, price=PRICE, trail=True)
    await rig.price(PRICE, T0 + 1)
    await rig.step(T0 + 8)
    assert calls == ["SPK"]


async def test_a_failing_lonjakan_does_not_hold_ai_perencana_and_is_reported(rig, monkeypatch):
    calls = recorded(rig, monkeypatch, spike_fails=True)
    with rig.sf() as s:
        save_settings(s, {"spike_enabled": True})
    await rig.price(PRICE, T0 + 1)
    await rig.step(T0 + 8)
    assert calls == ["SPK", "AIP"] and rig.r.trace.snapshot()["jobs"]["15m"]["ok"] is False


async def test_catch_up_runs_only_who_missed_the_close(rig, monkeypatch):
    calls = recorded(rig, monkeypatch)
    with rig.sf() as s:
        save_settings(s, {"spike_enabled": True})
        set_state(s, "planner_15m_ts", T0 - Q)
        set_state(s, "spike_15m_ts", T0)
    await rig.price(PRICE, T0 + 20)
    task = asyncio.create_task(rig.r._catch_up_15m(T0 + 20))
    for i in range(21, 27):
        await spin()
        await rig.price(PRICE, T0 + i)
    await asyncio.wait_for(task, 1)
    await spin()
    assert calls == ["AIP"]


async def test_restart_with_two_open_positions_replays_both(rig):
    """AI Perencana dan Lonjakan sama-sama punya posisi saat bot mati: masing-masing kena SL-nya sendiri."""
    a = rig.broker.open(order(sl=99_000.0), "PLAN", 24, T0, price=PRICE)
    b = rig.spk.open(order(sl=98_000.0), "SPIKE", 72, T0, price=PRICE, trail=True)
    set_last_tick(rig.sf, T0 + 30)
    bars = flat("Min1", T0, T0 + 600, PRICE)
    bars[5] = Candle(T0 + 300, PRICE, PRICE, 98_900.0, PRICE, 1.0)
    rig.feed.candles["Min1"] = bars
    rig.t = T0 + 600
    await rig.r.recover(T0 + 600)
    assert reload(rig.sf, a.id).exit_reason == "SL" and reload(rig.sf, b.id).status == "OPEN"
    bars[7] = Candle(T0 + 420, PRICE, PRICE, 97_900.0, PRICE, 1.0)
    await rig.r.recover(T0 + 600)
    assert reload(rig.sf, b.id).exit_reason in ("SL", "TRAIL")


async def test_a_failed_recovery_of_one_account_names_it_and_spares_the_other(rig, monkeypatch):
    b = rig.spk.open(order(sl=99_000.0), "SPIKE", 72, T0, price=PRICE, trail=True)
    rig.broker.open(order(sl=99_000.0), "PLAN", 24, T0, price=PRICE)

    def boom(*a):
        raise RuntimeError("db")
    monkeypatch.setattr(rig.broker, "replay_candle", boom)
    set_last_tick(rig.sf, T0 + 30)
    bars = flat("Min1", T0, T0 + 600, PRICE)
    bars[5] = Candle(T0 + 300, PRICE, PRICE, 98_900.0, PRICE, 1.0)
    rig.feed.candles["Min1"] = bars
    rig.t = T0 + 600
    await rig.r.recover(T0 + 600)
    assert reload(rig.sf, b.id).status == "CLOSED"
    assert any("pemulihan akun AI Perencana gagal" in x for x in rig.r.notifier.sent)
    assert not any("akun Lonjakan gagal" in x for x in rig.r.notifier.sent)


async def test_lonjakan_gets_ticks_and_funding(rig):
    t = rig.spk.open(order(sl=99_000.0), "SPIKE", 72, T0, price=PRICE, trail=True)
    rig.r._settle(Funding(0.001, T0 + 5), PRICE, T0 + 6)
    assert reload(rig.sf, t.id).funding_usdt > 0
    await rig.price(PRICE + 500, T0 + 10)
    assert reload(rig.sf, t.id).trail_best == PRICE + 500
    await rig.price(98_900.0, T0 + 20)
    assert reload(rig.sf, t.id).status == "CLOSED"


async def test_the_account_that_failed_its_15m_check_is_remembered_until_the_next_one(rig, monkeypatch):
    recorded(rig, monkeypatch, spike_fails=True)
    with rig.sf() as s:
        save_settings(s, {"planner_enabled": True, "spike_enabled": True})
    await rig.price(PRICE, T0 + 1)
    await rig.step(T0 + 8)
    assert rig.r.failed_15m == {"SPK"}
    recorded(rig, monkeypatch)
    during = []

    async def asking(c15, now, price):
        during.append(set(rig.r.failed_15m))
    monkeypatch.setattr(rig.planner, "on_15m_close", asking)
    await rig.price(PRICE, T0 + Q + 1)
    await rig.step(T0 + Q + 8)
    assert during == [{"SPK"}] and rig.r.failed_15m == set()  # status lama tetap menunjuk akun yang benar
