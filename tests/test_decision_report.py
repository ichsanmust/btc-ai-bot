"""Rapor keputusan AI Perencana: nasib skenario yang dibuang, pembanding tanpa AI, rally dan crash."""
import pytest

from bot import decision_report as dr
from bot.broker import FeeConfig
from bot.decision_report import (BASELINE, H, SKIPPED, Move, Rules, Tape, find_moves, judge_move, judge_scenario, levels,
                                 run_baseline, by_version, update_report)
from bot.engine.scenario import ENTERED
from bot.market.types import Candle
from bot.models import AIDecision, PlanScenario, ReportMove, ReportTrade, Trade
from bot.settings_store import BotSettings, get_state, put_state, save_settings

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
    assert find_moves(T0, T0 + 24 * H, slow, {("LONG", "SLOW"): m.ts}, T0 - 86400) == []
    assert find_moves(T0, T0 + 24 * H, slow, {}, T0 + 20 * H) == []  # mulai sebelum AI Perencana menyala


MOVE = Move(T0 + 2 * H, T0 + H, "SHORT", -4.1, "SLOW")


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
    m1 = path(T0 - 7 * 86400, *[P], *[(60, p) for _ in range(21) for p in (100_400, P, 99_600, P, 100_400, P, 99_600, P)],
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
        assert by_version(s)[0]["waiting"] == 1
    await run(T0 + 6 * H)
    await run(T0 + 7 * H)
    with sf() as s:
        rows = s.query(ReportTrade).filter(ReportTrade.scenario_id.isnot(None)).all()
        assert len(rows) == 1 and rows[0].source == SKIPPED and rows[0].r > 1.9
        out = by_version(s)[0]
        assert out["waiting"] == 0 and out["groups"][SKIPPED]["trades"] == 1 and out["verdict"] == "few"
        base = [(b.entry_ts, b.exit_ts) for b in s.query(ReportTrade).filter(ReportTrade.source == BASELINE).order_by(ReportTrade.id)]
        assert len(set(base)) == len(base)
        state = get_state(s, dr.STATE)
        assert state["moves"] == T0 + 3 * H and state["baseline"] > T0


async def test_job_does_nothing_before_the_first_scenario(session_factory):
    async def fetch(*a):
        raise AssertionError("tidak perlu candle")
    assert await update_report(session_factory, fetch, fetch, FEES, 0.004, 0.2, T0) == 0


def set_on(sf, on):
    with sf() as s:
        save_settings(s, {"planner_enabled": on})


def base_rows(sf):
    with sf() as s:
        return [(b.entry_ts, b.exit_ts, round(b.r, 9)) for b in
                s.query(ReportTrade).filter(ReportTrade.source == BASELINE).order_by(ReportTrade.entry_ts)]


def moves_of(sf):
    with sf() as s:
        return [(m.ts, m.side, m.kind) for m in s.query(ReportMove).order_by(ReportMove.ts)]


@pytest.fixture
def waves(session_factory):
    """72 jam yang bergelombang, cukup untuk beberapa trade pembanding."""
    legs = [(60, p) for _ in range(21) for p in (100_400, P, 99_600, P, 100_400, P, 99_600, P)]
    legs += [(60, p) for _ in range(9) for p in (100_500, 99_500, 100_100, 99_300, 101_800, 100_000, 99_400, 100_600)]
    m1 = path(T0 - 7 * 86400, P, *legs)

    async def go(sf, hours, off=(), broken=None):
        with sf() as s:
            s.add(scen(id=None, state="INVALID", ended_ts=T0 + 60))
            s.commit()
        for h in hours:
            now = T0 + h * H + 150
            set_on(sf, h not in off)

            async def fetch(tf, start, end):
                step = {"Min1": 60, "Min15": Q, "Min60": H}[tf]
                got = candles[tf]
                got = [c for c in got if start <= c.time and c.time + step <= min(end, now)]
                return broken(h, tf, got) if broken else got

            async def funding(start, end):
                return []
            await update_report(sf, fetch, funding, FEES, 0.004, 0.2, now)
    candles = {"Min1": m1}
    for tf, step in (("Min15", Q), ("Min60", H)):
        n = step // 60
        candles[tf] = [Candle(p[0].time, p[0].open, max(c.high for c in p), min(c.low for c in p), p[-1].close, 1.0)
                       for p in (m1[i:i + n] for i in range(0, len(m1), n))]
    return go


@pytest.fixture
def sf2(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from bot.models import Base
    engine = create_engine(f"sqlite:///{tmp_path / 'b.db'}")
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


async def test_switching_off_does_not_lose_what_came_before(waves, session_factory, sf2):
    await waves(session_factory, range(1, 72))
    full = base_rows(session_factory)
    assert len(full) == 2 and full[0][0] < T0 + 20 * H < full[0][1] and full[1][0] > T0 + 20 * H
    await waves(sf2, range(1, 72), off=range(20, 72))
    assert base_rows(sf2) == full[:1]
    with sf2() as s:
        assert get_state(s, dr.STATE)["baseline"] >= T0 + 70 * H


async def test_first_run_while_off_still_counts_the_history(waves, session_factory, sf2):
    await waves(session_factory, range(1, 49))
    await waves(sf2, [48], off=[48])
    assert base_rows(sf2) == base_rows(session_factory) != []


async def test_nothing_is_planned_or_blamed_while_the_bot_was_dead(waves, session_factory):
    await waves(session_factory, [1, 2, 60, 61, 62])
    assert all(x[0] <= T0 + 2 * H + 150 or x[0] >= T0 + 60 * H for x in base_rows(session_factory))
    with session_factory() as s:
        assert get_state(s, dr.STATE)["off"] == [[T0 + 2 * H + 150, T0 + 60 * H + 150]]


@pytest.mark.parametrize("bad", ["Min60", "Min15", "Min1", "hole"])
async def test_incomplete_candles_wait_for_the_next_run(waves, session_factory, sf2, bad):
    await waves(session_factory, [48, 49])

    def broken(h, tf, got):
        if h != 48:
            return got
        if bad == "hole":
            return got if tf != "Min60" else got[:-20] + got[-10:]
        return got if tf != bad else got[len(got) - 5:] if tf == "Min1" else []
    await waves(sf2, [48, 49], broken=broken)
    assert base_rows(sf2) == base_rows(session_factory) != []


async def test_a_permanent_hole_does_not_stop_the_report(waves, session_factory):
    hole = T0 + 20 * H
    await waves(session_factory, range(40, 60), broken=lambda h, tf, got: [c for c in got if not hole <= c.time < hole + 1800])
    with session_factory() as s:
        assert get_state(s, dr.STATE)["baseline"] > T0 + 48 * H


async def test_job_changes_nothing_but_its_own_tables(world):
    from sqlalchemy import text
    run, mexc, sf = world
    def dump():
        with sf() as s:
            return {t: s.execute(text(f"select * from {t}")).all() for t in
                    ("trades", "plan_scenarios", "accounts", "ai_decisions")} | {
                "state": s.execute(text("select * from bot_state where key != 'decision_report' order by key")).all()}
    with sf() as s:
        s.add(aip(filled_ts=T0 + 60, closed_ts=T0 + H))
        s.commit()
    before = dump()
    assert await run(T0 + 7 * H) > 0
    assert dump() == before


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
    assert by_version(session)[0]["verdict"] == "few"
    session.add(rt(BASELINE, 0.1))
    session.commit()
    out = by_version(session)[0]
    assert out["verdict"] == "better" and out["groups"][BASELINE]["avg_r"] == pytest.approx(0.1)
    session.add(rt(ENTERED, -20.0))
    session.commit()
    assert by_version(session)[0]["verdict"] == "worse"


def test_summary_counts_discarded_scenarios_like_one_account(session):
    session.add_all([rt(SKIPPED, 1.0, 0, 100), rt(SKIPPED, 1.0, 50, 90), rt(SKIPPED, -1.0, 100, 200), rt(SKIPPED, None)])
    session.commit()
    out = by_version(session)[0]
    assert out["groups"][SKIPPED]["trades"] == 2 and out["groups"][SKIPPED]["avg_r"] == 0 and out["no_entry"] == 1


def test_summary_lists_moves_with_the_live_result_of_the_trade(session):
    session.add(aip(status="OPEN", closed_ts=None, r_multiple=None))
    session.add_all([ReportMove(ts=T0, start_ts=T0, side="SHORT", pct=-4.1, kind="SLOW", result="CAUGHT", trade_id=7),
                     ReportMove(ts=T0 + 60, start_ts=T0, side="LONG", pct=4.0, kind="SLOW", result="MISSED", reason="tidak ada skenario")])
    session.commit()
    out = by_version(session)[0]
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
    m15 += [Candle(t + Q, P, P, 95_000.0, 95_000.0, 1.0), Candle(t + 2 * Q, 95_000.0, 95_000.0, 90_000.0, 94_500.0, 1.0)]
    got = find_moves(t + 2 * Q, t + 3 * Q, Tape([], m15, tape.h1), {}, T0 - 3 * 86400)
    assert [(m.side, round(m.pct, 1)) for m in got] == [("SHORT", -5.5)]


def test_a_scenario_rewritten_and_then_entered_counts_once(session):
    session.add_all([rt(ENTERED, 1.9, 8, 500), rt(SKIPPED, 1.9, 0, 500), rt(SKIPPED, -1.0, 600, 700)])
    session.commit()
    assert by_version(session)[0]["groups"][SKIPPED] == {"trades": 1, "win_rate": 0.0, "avg_r": -1.0}


def test_summary_shows_a_fast_move_inside_a_long_one_once(session):
    session.add_all([ReportMove(ts=T0 + H, start_ts=T0, side="LONG", pct=1.0, kind="FAST", result="MISSED"),
                     ReportMove(ts=T0 + 9 * H, start_ts=T0, side="LONG", pct=4.2, kind="SLOW", result="CAUGHT"),
                     ReportMove(ts=T0 + 2 * H, start_ts=T0, side="SHORT", pct=-1.0, kind="FAST", result="MISSED")])
    session.commit()
    out = by_version(session)[0]
    assert out["moves_total"] == 2 and [m["side"] for m in out["moves"]] == ["LONG", "SHORT"] and out["moves_caught"] == 1


def test_each_version_has_its_own_report(session):
    """Skenario ikut versi yang menulisnya, juga bila selesai atau masuk sesudah versi berikutnya dimulai."""
    start = T0 + 100
    put_state(session, "planner_versions", [start])
    rows = [scen(id=1, ts=T0, state="ENTERED"), scen(id=2, ts=start, state="ENTERED"), scen(id=3, ts=start - 1, state="EXPIRED"),
            scen(id=4, ts=start + 5, state="EXPIRED")]
    session.add_all(rows + [
        rt(ENTERED, -1.0, 200, 300, scenario_id=1), rt(ENTERED, 2.0, 400, 500, scenario_id=2),
        rt(SKIPPED, 1.0, 600, 700, scenario_id=3), rt(BASELINE, 0.5), rt(BASELINE, None),
        ReportMove(ts=start - 1, start_ts=T0, side="LONG", pct=4.0, kind="SLOW", result="CAUGHT"),
        ReportMove(ts=start + 50, start_ts=T0, side="LONG", pct=5.0, kind="SLOW", result="MISSED")])
    session.commit()
    new, old = by_version(session)
    assert [(x["version"], x["since"]) for x in (new, old)] == [(2, start), (1, None)]
    count = lambda d: [d["groups"][k]["trades"] for k in (ENTERED, SKIPPED, BASELINE)]  # noqa: E731
    assert count(new) == [1, 0, 0] and new["groups"][ENTERED]["avg_r"] == 2.0 and new["waiting"] == 1
    assert count(old) == [1, 1, 1] and old["groups"][ENTERED]["avg_r"] == -1.0 and old["waiting"] == 0
    assert (new["moves_total"], new["moves_caught"], old["moves_total"], old["moves_caught"]) == (1, 0, 1, 1)


def test_a_new_version_starts_empty(session):
    session.add(rt(ENTERED, -1.0))
    put_state(session, "planner_versions", [T0 + 100])
    session.commit()
    new, old = by_version(session)
    assert new["verdict"] == "few" and new["groups"][ENTERED] == {"trades": 0, "win_rate": old["groups"][SKIPPED]["win_rate"], "avg_r": None}
    assert new["moves"] == [] and old["groups"][ENTERED]["trades"] == 1


# ---- temuan review ----------------------------------------------------------------------------------------
def test_a_fast_move_does_not_hide_the_rally_after_it():
    tape = quiet_then((60, 101_000.0), (720, 105_500.0), (600, 103_000.0))
    got = find_moves(T0, T0 + 20 * H, tape, {}, T0 - 86400)
    assert [m.kind for m in got if m.side == "LONG"][0] == "FAST"
    slow = [m for m in got if m.kind == "SLOW"]
    assert len(slow) == 1 and slow[0].side == "LONG" and slow[0].pct >= 4


def test_moves_that_overlap_an_off_stretch_are_left_out():
    tape = quiet_then((60, 101_000.0), (300, 101_000.0))
    assert find_moves(T0, T0 + 5 * H, tape, {}, T0 - 86400)
    assert find_moves(T0, T0 + 5 * H, tape, {}, T0 - 86400, [[T0, T0 + 2 * H]]) == []


def test_stop_loss_too_close_is_not_a_result():
    h1 = hours(T0 - 40 * H, [P] * 40, wick=300.0)
    m1 = path(T0 + H, 99_700.0, (60, 100_000.0), (60, 101_800.0))
    row = judge_scenario(scen(state="REJECTED", touched_ts=T0 + H, ended_ts=T0 + 2 * H + 20, stop_loss=99_990.0),
                         None, Tape(m1, h1=h1), RULES, m1[-1].time + 60)
    assert row.r is None and row.note == "SL terlalu dekat"


def test_missed_confirmation_enters_at_the_candle_that_confirmed():
    m1 = path(T0 + H, 99_700.0, (60, 100_050.0), (60, 101_800.0))
    row = judge_scenario(scen(state="DROPPED", touched_ts=T0 + H, ended_ts=T0 + 2 * H, end_reason="konfirmasi terlewat"),
                         None, Tape(m1), RULES, m1[-1].time + 60)
    assert row.entry_ts == T0 + 2 * H and row.r > 1.9


def test_scenario_ended_by_a_spike_still_has_to_confirm():
    """The live check stopped at the spike, so nothing says it confirmed: the candles after it decide."""
    kw = dict(state="REJECTED", touched_ts=T0 + H, ended_ts=T0 + 2 * H + 8, end_reason="against_spike")
    confirmed = path(T0 + H, 99_700.0, (60, 100_050.0), (60, 101_800.0))  # candle yang tutup saat itu mengonfirmasi
    row = judge_scenario(scen(**kw), None, Tape(confirmed), RULES, confirmed[-1].time + 60)
    assert row.entry_ts == T0 + 2 * H and row.r > 1.9
    never = path(T0 + H, 99_700.0, (60, 99_800.0), (60 * 5, 99_800.0))
    row = judge_scenario(scen(**kw), None, Tape(never), RULES, never[-1].time + 60)
    assert row.r is None and row.note == "tidak terkonfirmasi"


def test_funding_settled_at_the_moment_of_entry_is_not_paid():
    m1 = path(T0, P, (60, 102_100.0))
    a = dr.hold("LONG", P, 99_000.0, 102_000.0, T0, 24, Tape(m1), RULES.mexc)
    assert dr.hold("LONG", P, 99_000.0, 102_000.0, T0, 24, Tape(m1, funding=[(T0, 0.01)]), RULES.mexc) == a
    assert dr.hold("LONG", P, 99_000.0, 102_000.0, T0, 24, Tape(m1, funding=[(T0 + 600, 0.01)]), RULES.mexc)[0] < a[0]


def test_brake_at_the_moment_of_the_move():
    st = RULES.settings
    full = [aip(id=i, created_ts=T0 + i, closed_ts=T0 + 60 + i, r_multiple=0.5, realized_pnl_usdt=1.0)
            for i in range(st.max_entries_per_day)]
    assert dr.brake_at(T0 + 30 * 60, full, st)[0] == "max_entries"
    assert dr.brake_at(T0 + 30 * 60, full, st, reset_ts=T0 + 1200) is None
    assert dr.brake_at(T0 - 60, full, st) is None and dr.brake_at(T0 + 2 * 86400, full, st) is None
    assert dr.brake_at(T0 + 9 * 86400, [aip(r_multiple=-10.5, realized_pnl_usdt=-100.0)], st) is None
    row = judge_move(MOVE, [], [], [], ("max_entries", {"entries": 5, "max": 5}))
    assert row.result == "REJECTED" and "5" in row.reason


def test_baseline_waiting_for_its_confirmation_stops_when_the_account_goes_off():
    tape = Tape(path(T0, P, (30, 99_400.0), (30, 99_800.0), (120, 101_800.0), (60, 101_800.0)), h1=zigzag())
    entry = run_baseline(T0, tape, RULES)[0][0].entry_ts
    assert run_baseline(T0, tape, RULES, [[entry - 300, None]])[0] == []
    assert len(run_baseline(T0, tape, RULES, [[entry + 60, None]])[0]) == 1  # posisi yang sudah terbuka tetap selesai


async def test_a_move_only_lonjakan_rode_is_missed_by_ai_perencana(waves, sf2):
    with sf2() as s:
        save_settings(s, {"spike_enabled": True})
        for side in ("LONG", "SHORT"):
            s.add(aip(id=None, account="SPK", category="SPIKE", side=side, filled_ts=T0, closed_ts=None, status="OPEN"))
        s.commit()
    await waves(sf2, range(0, 73))
    with sf2() as s:
        assert {m.result for m in s.query(ReportMove).filter(ReportMove.account == "SPK")} == {"CAUGHT"}
        mine = s.query(ReportMove).filter(ReportMove.account == "AIP").all()
        assert mine and all(m.result in ("MISSED", "REJECTED") and m.trade_id is None for m in mine)


# ---- rally dan crash dari sisi akun Lonjakan ----------------------------------------------------------
SKIP = [MOVE.ts - Q, "SHORT", "combined_risk", "risiko gabungan penuh"]
GAP = [MOVE.start_ts, "SHORT", "gap", "jeda 4 jam"]


@pytest.mark.parametrize("trades, skipped, want", [
    ([dict(side="SHORT", filled_ts=MOVE.ts, closed_ts=None)], [SKIP], ("CAUGHT", None, 7)),
    ([dict(side="LONG", filled_ts=T0, closed_ts=None)], [SKIP], ("WRONG_SIDE", None, 7)),
    ([], [GAP, SKIP], ("REJECTED", "risiko gabungan penuh", None)),
    ([], [GAP], ("REJECTED", "jeda 4 jam", None)),
    ([], [[MOVE.ts, "LONG", "late", "terlambat"]], ("MISSED", "tidak ada sinyal lonjakan atau tembus volume kuat", None)),
    ([], [[MOVE.start_ts - Q, *SKIP[1:]]], ("MISSED", "tidak ada sinyal lonjakan atau tembus volume kuat", None)),
])
def test_a_move_judged_for_lonjakan(trades, skipped, want):
    row = dr.judge_followed(MOVE, [aip(account="SPK", category="SPIKE", **t) for t in trades], skipped)
    assert (row.account, row.result, row.reason, row.trade_id) == ("SPK", *want)


def rows_of(sf, account):
    with sf() as s:
        return [(m.ts, m.side) for m in s.query(ReportMove).filter(ReportMove.account == account).order_by(ReportMove.ts)]


async def test_lonjakan_gets_its_own_moves_from_the_moment_it_is_switched_on(waves, sf2, session_factory):
    await waves(session_factory, range(0, 73))
    with sf2() as s:
        save_settings(s, {"spike_enabled": True})
    await waves(sf2, range(0, 73))
    assert rows_of(session_factory, "SPK") == [] and rows_of(session_factory, "AIP")
    assert rows_of(sf2, "AIP") == rows_of(session_factory, "AIP")
    assert rows_of(sf2, "SPK") and set(rows_of(sf2, "SPK")) <= set(rows_of(sf2, "AIP"))
    with sf2() as s:
        assert all(m["reason"] == "tidak ada sinyal lonjakan atau tembus volume kuat" for m in dr.followed_moves(s)[0]["moves"])
        assert dr.followed_moves(s)[0]["version"] == 1 and dr.followed_moves(s)[0]["moves_caught"] == 0
        assert by_version(s)[0]["moves_total"] == len(rows_of(sf2, "AIP"))  # tidak tercampur


async def test_lonjakan_moves_are_kept_while_ai_perencana_is_off(waves, sf2):
    with sf2() as s:
        save_settings(s, {"spike_enabled": True})
    await waves(sf2, range(0, 73), off=range(1, 73))
    assert rows_of(sf2, "AIP") == [] and rows_of(sf2, "SPK")


async def test_moves_of_lonjakan_follow_its_own_versions(session_factory):
    with session_factory() as s:
        for account, ts in (("AIP", T0), ("SPK", T0), ("SPK", T0 + 9 * H)):
            s.add(ReportMove(account=account, ts=ts, start_ts=ts - H, side="LONG", pct=4.2, kind="FAST", result="MISSED"))
        put_state(s, "spike_versions", [T0 + 5 * H])
        s.commit()
        assert [(d["version"], d["moves_total"], d["moves"][0]["ts"]) for d in dr.followed_moves(s)] == [
            (2, 1, T0 + 9 * H), (1, 1, T0)]
