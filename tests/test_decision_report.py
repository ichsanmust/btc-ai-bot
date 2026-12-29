"""Rapor keputusan AI Perencana: nasib skenario yang dibuang, pembanding tanpa AI, rally dan crash."""
import pytest

from bot import decision_report as dr
from bot.broker import FeeConfig
from bot.decision_report import (BASELINE, H, SKIPPED, Move, Rules, Tape, find_moves, judge_move, judge_scenario, levels,
                                 run_baseline, summary, update_report)
from bot.engine.scenario import ENTERED
from bot.market.types import Candle
from bot.models import AIDecision, PlanScenario, ReportMove, ReportTrade, Trade
from bot.settings_store import BotSettings, get_state, save_settings

T0 = 1_797_120_000  # tengah malam UTC
Q = 900
FEES = FeeConfig(0.02, 0.0, 0.02)
RULES = Rules(BotSettings(max_hold_hours=24), FEES, 0.004, 0.2)
P = 100_000.0


def path(start, *points, step=60):
    """Candles of `step` seconds through (minutes, price) legs, starting at the first price."""
    out, t, price = [], start, points[0]
    for minutes, target in points[1:]:
        n = minutes * 60 // step
        for k in range(1, n + 1):
            new = price + (target - price) * k / n
            old = out[-1].close if out else price
            out.append(Candle(t, old, max(old, new), min(old, new), new, 1.0))
            t += step
        price = target
    return out


def scen(**kw):
    base = dict(id=1, decision_id=1, ts=T0, renewed_ts=T0, side="LONG", zone_low=99_400.0, zone_high=99_800.0,
                confirm_price=100_000.0, stop_loss=99_300.0, take_profit=101_700.0, invalid_price=99_350.0, reason="x",
                state="EXPIRED", touched_ts=None, ended_ts=T0 + 2 * H, end_reason=None, trade_id=None)
    return PlanScenario(**(base | kw))


def aip(**kw):
    base = dict(id=7, period_id=1, account="AIP", category="PLAN", side="LONG", order_type="MARKET", status="CLOSED",
                entry_price=P, fill_price=P, base_price=None, sl_initial=99_000.0, sl_current=99_000.0, tp_initial=102_000.0,
                tp=102_000.0, qty=0.01, qty_open=0.0, leverage=2, liq_price=5e4, risk_usdt=10.0, max_hold_hours=24,
                created_ts=T0, filled_ts=T0, deadline_ts=T0 + 86400, closed_ts=T0 + H, r_multiple=0.4)
    return Trade(**(base | kw))


# ---- skenario yang dibuang ------------------------------------------------------------------
def test_expired_scenario_that_confirms_later_becomes_a_result():
    tape = Tape(path(T0 + 2 * H, P + 200, (20, 99_700.0), (10, 100_050.0), (60, 101_800.0)))
    row = judge_scenario(scen(), None, tape, RULES, tape.end)
    assert row.source == SKIPPED and row.entry_ts == T0 + 2 * H + 1800 and row.exit_ts > row.entry_ts
    assert row.entry_price == pytest.approx(100_050 * 1.0002)
    risk = row.entry_price - 99_300
    fees = (row.entry_price * 0.08 + 101_700 * 0.06) / 100  # fee API MEXC
    assert row.r == pytest.approx((101_700 - row.entry_price - fees) / risk)


def test_short_scenario_is_mirrored():
    s = scen(side="SHORT", zone_low=100_200.0, zone_high=100_600.0, confirm_price=100_000.0, stop_loss=100_700.0,
             take_profit=98_300.0, invalid_price=100_650.0)
    tape = Tape(path(T0 + 2 * H, P - 200, (20, 100_300.0), (10, 99_950.0), (60, 98_200.0)))
    row = judge_scenario(s, None, tape, RULES, tape.end)
    assert row.r > 1.9 and row.entry_price < 99_950


def test_scenario_that_never_confirms_is_not_a_loss():
    tape = Tape(path(T0 + 2 * H, P + 200, (300, P + 200)))
    row = judge_scenario(scen(), None, tape, RULES, tape.end)
    assert row.r is None and row.note == "tidak terkonfirmasi"
    tape = Tape(path(T0 + 2 * H, P + 200, (60, 99_000.0), (60, 101_000.0)))
    row = judge_scenario(scen(), None, tape, RULES, tape.end)
    assert row.r is None and row.note == "harga batal tertembus"
    assert judge_scenario(scen(state="INVALID"), None, Tape([]), RULES, T0).note == "harga batal tertembus"


def test_scenario_waits_until_four_hours_after_it_was_last_kept():
    flat = path(T0 + 2 * H, P + 200, (110, P + 200))
    assert judge_scenario(scen(), None, Tape(flat), RULES, flat[-1].time + 60) is None  # belum 4 jam sejak ditulis
    late = Tape(path(T0 + 2 * H, P + 200, (130, P + 200), (20, 99_700.0), (15, 100_050.0), (60, 101_800.0)))
    assert judge_scenario(scen(), None, late, RULES, late.end).note == "tidak terkonfirmasi"
    assert judge_scenario(scen(renewed_ts=T0 + H), None, late, RULES, late.end).r > 0


def test_scenario_already_touched_only_needs_the_confirmation():
    tape = Tape(path(T0 + 2 * H, 99_900.0, (15, 100_050.0), (60, 101_800.0)))
    assert judge_scenario(scen(touched_ts=T0 + H), None, tape, RULES, tape.end).r > 0


def test_scenario_rejected_at_confirmation_enters_at_that_close():
    tape = Tape(path(T0 + H, 99_700.0, (60, 100_100.0), (60, 99_200.0)))
    row = judge_scenario(scen(state="REJECTED", touched_ts=T0 + H, ended_ts=T0 + 2 * H + 20, end_reason="net_rr_too_low"),
                         None, tape, RULES, tape.end)
    assert row.entry_ts == T0 + 2 * H and row.r < -1
    row = judge_scenario(scen(state="REJECTED", ended_ts=T0 + 2 * H + 20, take_profit=100_050.0), None, tape, RULES, tape.end)
    assert row.r is None and row.note == "harga masuk di luar SL dan TP"


def test_entered_scenario_is_the_trade_left_alone():
    t = aip(fill_price=100_300.0, base_price=P, filled_ts=T0 + 20)  # ditambah setelah masuk
    tape = Tape(path(T0, P, (120, 102_100.0)))
    row = judge_scenario(scen(state=ENTERED, trade_id=7, ended_ts=T0 + 20), t, tape, RULES, tape.end)
    assert row.source == ENTERED and row.entry_price == P and row.r == pytest.approx((2000 - 80 - 61.2) / 1000)


def test_unfinished_result_waits_and_lost_candles_end_it():
    tape = Tape(path(T0 + 2 * H, 99_900.0, (60, 100_100.0)))
    s = scen(touched_ts=T0 + H)
    assert judge_scenario(s, None, tape, RULES, tape.end) is None
    gone = Tape(path(T0 + 9 * 86400, P, (60, P)))  # candle saat skenario itu hidup sudah tidak ada
    row = judge_scenario(s, None, gone, RULES, T0 + 9 * 86400)
    assert row.r is None and row.note == "candle tidak tersedia"


# ---- pembanding tanpa AI ----------------------------------------------------------------------
def hours(start, prices, wick=100.0):
    return [Candle(start + i * H, p, p + wick, p - wick, p, 1.0) for i, p in enumerate(prices)]


def test_levels_are_the_nearest_swings_and_yesterday():
    h1 = hours(T0 - 24 * H, [P] * 5 + [99_000.0] + [P] * 5 + [101_500.0] + [P] * 12)
    assert levels(h1, P) == (98_900.0, 101_600.0)
    assert levels(h1, 98_000.0)[0] is None
    assert levels([], P) == (None, None)


def zigzag():
    """Support 99,300 and resistance 100,700 with ATR about 400."""
    return hours(T0 - 72 * H, [P, 100_300, 100_500, 100_300, P, 99_700, 99_500, 99_700] * 9, wick=200.0)


def test_baseline_enters_on_a_bounce_and_moves_its_cursor():
    h1 = zigzag()
    m1 = path(T0, P, (30, 99_400.0), (30, 99_800.0), (120, 101_800.0), (60, 101_800.0))
    trades, cursor = run_baseline(T0, Tape(m1, h1=h1), RULES)
    assert [(t.source, t.side) for t in trades] == [(BASELINE, "LONG")]
    t = trades[0]
    assert t.r > 1 and t.entry_ts % Q == 0 and t.exit_ts <= cursor and cursor % H == 0
    assert run_baseline(cursor, Tape(m1, h1=h1), RULES)[0] == []


def test_baseline_run_in_pieces_equals_one_run():
    h1 = zigzag()
    m1 = path(T0, P, (30, 99_400.0), (30, 99_800.0), (120, 101_800.0), (90, 100_100.0), (240, 99_450.0), (45, 99_900.0),
              (300, 98_000.0))
    whole = [(t.entry_ts, t.exit_ts, t.r) for t in run_baseline(T0, Tape(m1, h1=h1), RULES)[0]]
    parts, cursor = [], T0
    for n in range(20, len(m1) + 20, 20):
        got, cursor = run_baseline(cursor, Tape(m1[:n], h1=h1), RULES)
        parts += [(t.entry_ts, t.exit_ts, t.r) for t in got]
    assert parts == whole and len(whole) >= 1


# ---- rally dan crash -----------------------------------------------------------------------------
def quiet_then(*legs):
    m15 = path(T0 - 2 * 86400, P, (2 * 1440, P), *legs, step=Q)
    h1 = [Candle(c.time, P, P + 100, P - 100, P, 1.0) for c in m15 if c.time % H == 0]
    return Tape([], m15, h1)


def test_fast_and_slow_moves_are_found_once():
    fast = quiet_then((30, 98_500.0), (600, 98_500.0))
    (m,) = find_moves(T0, T0 + 10 * H, fast, {}, T0 - 86400)
    assert m.side == "SHORT" and m.pct < -0.6 and m.ts <= T0 + 1800
    slow = quiet_then((1200, 104_500.0), (300, 104_500.0))
    slow.h1[:] = [Candle(c.time, P, P + 2_000, P - 2_000, P, 1.0) for c in slow.h1]  # ATR besar: tidak terhitung cepat
    (m,) = find_moves(T0, T0 + 24 * H, slow, {}, T0 - 86400)
    assert m.side == "LONG" and 4 <= m.pct < 4.3
    assert find_moves(T0, T0 + 24 * H, slow, {"LONG": m.ts}, T0 - 86400) == []
    assert find_moves(T0, T0 + 24 * H, slow, {}, T0 + 20 * H) == []  # mulai sebelum AI Perencana menyala


MOVE = Move(T0 + 2 * H, T0 + H, "SHORT", -4.1)


@pytest.mark.parametrize("trades, scenarios, want", [
    ([dict(side="SHORT", filled_ts=T0, closed_ts=None)], [], ("CAUGHT", None, 7)),
    ([dict(side="SHORT", filled_ts=T0 + 5 * H, closed_ts=T0 + 6 * H)], [], ("CAUGHT", None, 7)),
    ([dict(side="SHORT", filled_ts=T0, closed_ts=T0 + H + 60)], [], ("MISSED", "tidak ada skenario", None)),
    ([dict(side="SHORT", filled_ts=T0 + 7 * H, closed_ts=None)], [], ("MISSED", "tidak ada skenario", None)),
    ([dict(side="LONG", filled_ts=T0, closed_ts=None)], [], ("WRONG_SIDE", None, 7)),
    ([], [dict(side="SHORT", state="EXPIRED")], ("MISSED", "harga tidak masuk zona skenario SHORT", None)),
    ([], [dict(side="SHORT", state="EXPIRED", touched_ts=T0 + H)], ("MISSED", "skenario SHORT tidak terkonfirmasi", None)),
    ([], [dict(side="LONG")], ("MISSED", "tidak ada skenario SHORT, hanya arah sebaliknya", None)),
    ([], [dict(side="SHORT", ended_ts=T0 + 60)], ("MISSED", "tidak ada skenario", None)),
])
def test_move_result(trades, scenarios, want):
    row = judge_move(MOVE, [aip(**t) for t in trades], [scen(**s) for s in scenarios], [])
    assert (row.result, row.reason, row.trade_id) == want


def test_move_rejected_and_ai_reasons():
    row = judge_move(MOVE, [], [scen(side="SHORT", state="REJECTED", end_reason="planner_stop")], [])
    assert row.result == "REJECTED" and row.reason and row.reason != "planner_stop"
    def said(**kw):
        return AIDecision(ts=T0 + H + 60, **kw)
    assert judge_move(MOVE, [], [], [said(action="NONE", status="NO_ACTION")]).reason == "AI tidak melihat peluang"
    assert judge_move(MOVE, [], [], [said(action="FAILED", status="FAILED")]).reason == "AI gagal menjawab"


# ---- pekerjaan per jam ------------------------------------------------------------------------------
class Mexc:
    """Closed candles up to `now` from one 1m path."""

    def __init__(self, m1):
        self.m1, self.now, self.asked = m1, 0, []

    async def fetch(self, tf, start, end):
        self.asked.append((tf, start, end))
        step = {"Min1": 60, "Min15": Q, "Min60": H}[tf]
        out = []
        for a in range(-(-start // step) * step, min(end, self.now) - step + 1, step):
            part = [c for c in self.m1 if a <= c.time < a + step] if step == 60 else self._part(a, step)
            if part:
                out.append(Candle(a, part[0].open, max(c.high for c in part), min(c.low for c in part), part[-1].close, 1.0))
        return out

    def _part(self, a, step):
        i = (a - self.m1[0].time) // 60
        return self.m1[i:i + step // 60] if i >= 0 else []

    async def funding(self, start, end):
        return []


@pytest.fixture
def world(session_factory):
    m1 = path(T0 - 4 * 86400, *[P], *[(60, p) for _ in range(12) for p in (100_400, P, 99_600, P, 100_400, P, 99_600, P)],
              (30, 99_700.0), (30, 100_050.0), (60, 101_800.0), (600, 101_800.0))
    mexc = Mexc(m1)

    async def fast(tf, start, end):
        if tf != "Min1":
            return await Mexc.fetch(mexc, tf, start, end)
        mexc.asked.append((tf, start, end))
        return [c for c in m1 if start <= c.time and c.time + 60 <= min(end, mexc.now)]
    mexc.get = fast
    with session_factory() as s:
        save_settings(s, {"planner_enabled": True})
        s.add(scen(id=None, state="REPLACED", ended_ts=T0 + 60))
        s.commit()

    async def run(now):
        mexc.now = now
        return await update_report(session_factory, mexc.get, mexc.funding, FEES, 0.004, 0.2, now)
    return run, mexc, session_factory


async def test_job_stores_each_result_once(world):
    run, mexc, sf = world
    assert await run(T0 + 90 * 60) == 0  # skenario terkonfirmasi, trade-nya belum selesai
    with sf() as s:
        assert summary(s)["waiting"] == 1
    await run(T0 + 6 * H)
    await run(T0 + 7 * H)
    with sf() as s:
        rows = s.query(ReportTrade).filter(ReportTrade.scenario_id.isnot(None)).all()
        assert len(rows) == 1 and rows[0].source == SKIPPED and rows[0].r > 1.9
        out = summary(s)
        assert out["waiting"] == 0 and out["groups"][SKIPPED]["trades"] == 1 and out["verdict"] == "few"
        base = [(b.entry_ts, b.exit_ts) for b in s.query(ReportTrade).filter(ReportTrade.source == BASELINE).order_by(ReportTrade.id)]
        assert len(set(base)) == len(base)
        state = get_state(s, dr.STATE)
        assert state["moves"] == T0 + 3 * H and state["baseline"] > T0


async def test_job_does_nothing_before_the_first_scenario(session_factory):
    async def fetch(*a):
        raise AssertionError("tidak perlu candle")
    assert await update_report(session_factory, fetch, fetch, FEES, 0.004, 0.2, T0) == 0


async def test_baseline_and_moves_pause_while_the_account_is_off(world):
    run, mexc, sf = world
    with sf() as s:
        save_settings(s, {"planner_enabled": False})
    now = T0 + 7 * H + 150
    await run(now)
    with sf() as s:
        assert s.query(ReportTrade).filter(ReportTrade.source == BASELINE).count() == 0
        assert s.query(ReportTrade).count() == 1  # skenario lama tetap dinilai
        assert s.query(ReportMove).count() == 0
        assert get_state(s, dr.STATE) == {"baseline": T0 + 8 * H, "moves": now, "since": now}


async def test_job_asks_for_a_bounded_stretch_of_minutes(world):
    run, mexc, sf = world
    await run(T0 + 40 * 86400)
    (tf, start, end), = [a for a in mexc.asked if a[0] == "Min1"]
    assert end - start <= dr.SPAN_S and start >= T0 + 40 * 86400 - dr.HISTORY_S


# ---- ringkasan ------------------------------------------------------------------------------------------
def rt(source, r, at=0, exit_at=None, **kw):
    return ReportTrade(source=source, side="LONG", ts=T0, stop_loss=1.0, take_profit=2.0, r=r,
                       entry_ts=None if r is None else T0 + at, exit_ts=None if r is None else T0 + (exit_at or at + 1), **kw)


def test_summary_compares_ai_with_the_baseline(session):
    n = dr.MIN_RESULTS
    session.add_all([rt(ENTERED, 0.5) for _ in range(n)] + [rt(BASELINE, 0.1) for _ in range(n - 1)])
    session.commit()
    assert summary(session)["verdict"] == "few"
    session.add(rt(BASELINE, 0.1))
    session.commit()
    out = summary(session)
    assert out["verdict"] == "better" and out["groups"][BASELINE]["avg_r"] == pytest.approx(0.1)
    session.add(rt(ENTERED, -20.0))
    session.commit()
    assert summary(session)["verdict"] == "worse"


def test_summary_counts_discarded_scenarios_like_one_account(session):
    session.add_all([rt(SKIPPED, 1.0, 0, 100), rt(SKIPPED, 1.0, 50, 90), rt(SKIPPED, -1.0, 100, 200), rt(SKIPPED, None)])
    session.commit()
    out = summary(session)
    assert out["groups"][SKIPPED]["trades"] == 2 and out["groups"][SKIPPED]["avg_r"] == 0 and out["no_entry"] == 1


def test_summary_lists_moves_with_the_live_result_of_the_trade(session):
    session.add(aip(status="OPEN", closed_ts=None, r_multiple=None))
    session.add_all([ReportMove(ts=T0, start_ts=T0, side="SHORT", pct=-4.1, result="CAUGHT", trade_id=7),
                     ReportMove(ts=T0 + 60, start_ts=T0, side="LONG", pct=4.0, result="MISSED", reason="tidak ada skenario")])
    session.commit()
    out = summary(session)
    assert (out["moves_total"], out["moves_caught"]) == (2, 1)
    assert [m["side"] for m in out["moves"]] == ["LONG", "SHORT"] and out["moves"][1]["r"] is None


def test_a_slow_move_must_still_be_running():
    """Turun 4,5% lalu memantul di tengah: bukan crash lagi saat pantulannya ditutup, dan bukan dua gerak sekaligus."""
    tape = quiet_then((600, 104_500.0), (600, 99_500.0), (300, 101_500.0))
    tape.h1[:] = [Candle(c.time, P, P + 2_000, P - 2_000, P, 1.0) for c in tape.h1]
    got = find_moves(T0, T0 + 25 * H, tape, {}, T0 - 86400)
    assert [m.side for m in got] == ["LONG", "SHORT"] and len({m.ts for m in got}) == 2
    after = T0 + 20 * H + Q  # harga sudah memantul, titik tertingginya masih dalam 24 jam
    assert [m.side for m in find_moves(after, T0 + 25 * H, tape, {}, T0 - 86400)] == []


def test_two_directions_at_one_close_keep_the_larger():
    tape = quiet_then((15, P))
    m15 = tape.m15[:-2]
    t = m15[-1].time
    m15 += [Candle(t + Q, P, P, 90_000.0, 90_500.0, 1.0), Candle(t + 2 * Q, 90_500.0, 94_600.0, 90_400.0, 94_500.0, 1.0)]
    m15[-2] = Candle(t + Q, P, P, 90_000.0, 95_000.0, 1.0)
    got = find_moves(t + 2 * Q, t + 3 * Q, Tape([], m15, tape.h1), {}, T0 - 3 * 86400)
    assert [(m.side, round(m.pct, 1)) for m in got] == [("SHORT", -5.5)]
