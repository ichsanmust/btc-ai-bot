"""Akun Lonjakan (SPK) ikut lonjakan: kode masuk market, tanpa TP, keluar lewat trailing stop. AI tidak dipanggil."""
import pytest

from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.engine import follow
from bot.engine.follow import FollowRunner
from bot.engine.spike import RecentSpike
from bot.models import Account, Setting, Trade
from bot.settings_store import get_state, save_settings, set_state
from bot.web.api import trade_dict
from tests.test_ai_runner import PRICE
from tests.test_planner import LONG, Q, SHORT, T0, ask, enter, plan, rig, rows  # noqa: F401 (fixture)

A = 400.0  # ATR sebelum lonjakan


@pytest.fixture
def spk(rig):  # noqa: F811
    """(Lonjakan, its broker), next to the AI Perencana of `rig` on the same market."""
    planner, _, _, _, notifier, hub, market = rig
    sf = planner.session_factory
    broker = PaperBroker("SPK", sf, FeeConfig(0.02, 0.0, 0.02))
    with sf() as s:
        save_settings(s, {"spike_enabled": True})
    return FollowRunner(sf, broker, notifier, hub, market, Env(_env_file=None, liq_buffer_pct=0.2), planner=planner), broker


def spike(side="UP", ts=T0):
    return RecentSpike(side, ts, A)


def save(r, **changes):
    with r.session_factory() as s:
        save_settings(s, changes)


def reload(r, trade_id):
    with r.session_factory() as s:
        return s.get(Trade, trade_id)


async def go(spk, side="UP", ts=T0, price=PRICE):
    r, broker = spk
    r.market.spiked = spike(side, ts)
    await r.on_tick(price, ts + 7)
    await r.on_15m_close(ts + 8, price)
    return broker.active_trade()


# ---- the rules that moved here unchanged -----------------------------------------------------------
@pytest.mark.parametrize("side, want, d", [("UP", "LONG", 1), ("DOWN", "SHORT", -1)])
async def test_a_spike_is_followed_at_once(rig, spk, side, want, d):  # noqa: F811
    t = await go(spk, side)
    assert (t.account, t.category, t.side, t.order_type, t.status) == ("SPK", "SPIKE", want, "MARKET", "OPEN")
    assert t.sl_initial == pytest.approx(PRICE - d * 2 * A) and t.tp is None and t.trail_active
    assert t.max_hold_hours == 72 and t.risk_usdt == pytest.approx(10.0)
    _, _, ag, pm, notifier, *_ = rig
    assert ag.calls == [] and pm.calls == []
    assert any(x.startswith(f"Lonjakan {want}") and "ikut lonjakan" in x and "TP: trailing" in x for x in notifier.sent)
    assert not any("dikurangi" in x for x in notifier.sent)


async def test_stop_follows_the_best_price_at_four_atr(spk):
    r, broker = spk
    t = await go(spk)
    risk = t.fill_price - t.sl_initial
    await r.on_5m_trail(T0 + 300)
    assert broker.active_trade().sl_current == t.sl_initial  # belum cukup jauh untuk menggeser SL
    await r.on_tick(PRICE + 3000, T0 + 400)
    await r.on_5m_trail(T0 + 600)
    assert broker.active_trade().sl_current == pytest.approx(PRICE + 3000 - 2 * risk)
    await r.on_tick(PRICE + 2500, T0 + 700)
    await r.on_5m_trail(T0 + 900)
    assert broker.active_trade().sl_current == pytest.approx(PRICE + 3000 - 2 * risk)  # tidak dilonggarkan
    await r.on_tick(PRICE + 1300, T0 + 1000)
    assert broker.active_trade() is None
    closed = reload(r, t.id)
    assert closed.exit_reason == "TRAIL" and closed.r_multiple > 1


async def test_first_stop_is_a_plain_stop_loss(spk):
    r, _ = spk
    t = await go(spk)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    assert reload(r, t.id).exit_reason == "SL" and r.pending_reentry is None


async def test_sharp_moves_against_it_call_nobody(spk):
    r, broker = spk
    t = await go(spk)
    await r.on_tick(PRICE + 1000, T0 + 60)
    await r.on_tick(PRICE - 600, T0 + 120)  # gerak darurat dan dekat SL
    await r.on_15m_close(T0 + Q + 8, PRICE - 600)
    await r.drain()
    assert broker.active_trade().sl_current == t.sl_initial


async def test_one_entry_per_side_in_four_hours(spk):
    r, _ = spk
    t = await go(spk)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    assert await go(spk, ts=T0 + Q) is None  # lonjakan yang sama masih terbaca di candle berikutnya
    assert (await go(spk, "DOWN", ts=T0 + 2 * Q)).side == "SHORT"
    await r.on_tick(PRICE + 900, T0 + 3 * Q)
    assert (await go(spk, ts=T0 + 16 * Q)).side == "LONG"


async def test_a_gap_started_before_the_split_still_counts(spk):
    r, _ = spk
    with r.session_factory() as s:
        set_state(s, "planner_spikes", {"UP": T0 - Q})
    assert await go(spk) is None


async def test_an_older_spike_is_not_chased(spk):
    r, broker = spk
    r.market.spiked = spike(ts=T0 - Q)
    await r.on_15m_close(T0 + 8, PRICE)
    assert broker.active_trade() is None


async def test_a_late_check_does_not_chase_the_spike(spk):
    """After a restart the 15m close can be checked minutes later, when the move may be over."""
    r, broker = spk
    r.market.spiked = spike()
    await r.on_tick(PRICE - 1800, T0 + 840)
    await r.on_15m_close(T0 + 841, PRICE - 1800)
    assert broker.active_trade() is None


async def test_a_spike_trade_is_reversed_by_the_opposite_spike(spk):
    r, _ = spk
    first = await go(spk)
    assert (await go(spk, ts=T0 + 17 * Q)).id == first.id  # searah: dibiarkan
    t = await go(spk, "DOWN", ts=T0 + 18 * Q)
    assert t.id != first.id and (t.category, t.side) == ("SPIKE", "SHORT")
    closed = reload(r, first.id)
    assert closed.exit_reason == "SPIKE_FLIP" and closed.closed_ts == t.filled_ts
    with r.session_factory() as s:  # ukuran dari saldo sesudah ditutup
        assert t.risk_usdt == pytest.approx(s.get(Account, "SPK").balance * 0.01)


async def test_a_loss_that_reaches_a_limit_closes_without_a_new_entry(rig, spk):  # noqa: F811
    r, _ = spk
    first = await go(spk)
    save(r, spike_max_losing_streak=1)
    assert await go(spk, "DOWN", ts=T0 + 2 * Q, price=PRICE - 200) is None
    assert reload(r, first.id).exit_reason == "SPIKE_FLIP"
    assert any("ditutup, melawan lonjakan" in x for x in rig[4].sent)


@pytest.mark.parametrize("off", [{"spike_enabled": False}, {"bot_enabled": False}])
async def test_switched_off_means_no_entry_but_the_stop_still_moves(spk, off):
    r, broker = spk
    t = await go(spk)
    save(r, **off)
    assert (await go(spk, "DOWN", ts=T0 + 2 * Q)).id == t.id
    await r.on_tick(PRICE + 3000, T0 + 3 * Q)
    await r.on_5m_trail(T0 + 3 * Q + 5)
    assert broker.active_trade().sl_current > t.sl_initial
    await r.on_tick(PRICE - 2000, T0 + 4 * Q)
    assert broker.active_trade() is None and await go(spk, "DOWN", ts=T0 + 30 * Q) is None


async def test_a_trade_has_no_tp_on_the_web(spk):
    assert trade_dict(await go(spk))["tp_initial"] is None


# ---- limits of its own -----------------------------------------------------------------------------
async def test_ai_perencana_settings_do_not_touch_it(spk):
    r, _ = spk
    save(r, planner_enabled=False, planner_risk_pct=0.2, planner_max_entries=1)
    assert (await go(spk)).risk_usdt == pytest.approx(10.0)


async def test_its_own_settings_hold(spk):
    r, _ = spk
    save(r, spike_risk_pct=0.5, spike_max_entries=1)
    t = await go(spk)
    assert t.risk_usdt == pytest.approx(5.0)
    await r.on_tick(t.sl_initial - 1, T0 + 60)
    assert await go(spk, "DOWN", ts=T0 + Q) is None  # jatah entry hari ini habis


async def test_trades_of_ai_perencana_do_not_use_up_its_day(rig, spk):  # noqa: F811
    r, _ = spk
    save(r, spike_max_entries=1, spike_max_losing_streak=1)
    old = await enter(rig)
    rig[1].close(old.id, old.fill_price - 300, T0 + Q + 60)
    assert await go(spk, ts=T0 + 2 * Q) is not None


async def test_a_large_total_loss_warns_once_and_stops_nothing(rig, spk):  # noqa: F811
    r, _ = spk
    with r.session_factory() as s:
        s.add(Trade(period_id=1, account="SPK", category="SPIKE", side="LONG", order_type="MARKET", status="CLOSED",
                    entry_price=1.0, fill_price=1.0, sl_initial=0.9, sl_current=0.9, tp_initial=1.0, qty=1.0, qty_open=0.0,
                    leverage=1, liq_price=0.1, risk_usdt=1.0, max_hold_hours=72, created_ts=T0 - 9 * 86400,
                    filled_ts=T0 - 9 * 86400, closed_ts=T0 - 9 * 86400 + 60, r_multiple=-10.2, exit_reason="SL"))
        s.commit()
    assert await go(spk) is not None
    await r.on_15m_close(T0 + Q + 8, PRICE)
    warned = [x for x in rig[4].sent if "Bot tetap membuka posisi" in x]
    assert len(warned) == 1 and warned[0].startswith("Lonjakan: total versi 1 sudah -10.20R dari 1 trade")


# ---- next to a position of AI Perencana ------------------------------------------------------------
@pytest.mark.parametrize("sc, side, want", [(SHORT, "UP", "LONG"), (LONG, "DOWN", "SHORT")])
async def test_an_opposite_planned_position_is_closed_first(rig, spk, sc, side, want):  # noqa: F811
    r, _ = spk
    _, aip, ag, pm, notifier, *_ = rig
    old = await enter(rig, sc)
    asked, sent = len(ag.calls), len(notifier.sent)
    t = await go(spk, side, ts=T0 + 2 * Q, price=old.fill_price)
    closed = reload(r, old.id)
    assert (t.account, t.category, t.side) == ("SPK", "SPIKE", want) and aip.active_trade() is None
    assert closed.account == "AIP" and closed.exit_reason == "SPIKE_FLIP" and closed.closed_ts == t.filled_ts
    assert t.risk_usdt == pytest.approx(10.0)  # risiko posisi yang ditutup tidak lagi dihitung
    assert pm.calls == [] and len(ag.calls) == asked
    assert notifier.sent[sent].startswith("AI Perencana") and "ditutup, melawan lonjakan" in notifier.sent[sent]
    assert notifier.sent[sent + 1].startswith("Lonjakan")


async def test_the_closed_positions_risk_does_not_block_the_entry(rig, spk):  # noqa: F811
    r, _ = spk
    save(r, combined_risk_pct=1.0)
    old = await enter(rig, SHORT)
    t = await go(spk, ts=T0 + 2 * Q, price=old.fill_price)
    assert t is not None and t.risk_usdt == pytest.approx(10.0)


@pytest.mark.parametrize("why", ["limit", "late", "off"])
async def test_the_planned_position_stays_when_lonjakan_may_not_enter(rig, spk, why):  # noqa: F811
    r, broker = spk
    old = await enter(rig, SHORT)
    late = 600 if why == "late" else 0
    if why == "limit":
        first = await go(spk, "DOWN", ts=T0 + 2 * Q, price=old.fill_price)
        broker.close(first.id, old.fill_price, T0 + 2 * Q + 60)
        save(r, spike_max_entries=1)
    elif why == "off":
        save(r, spike_enabled=False)
    r.market.spiked = spike(ts=T0 + 3 * Q)
    await r.on_tick(old.fill_price, T0 + 3 * Q + 7 + late)
    await r.on_15m_close(T0 + 3 * Q + 8 + late, old.fill_price)
    assert broker.active_trade() is None and rig[1].active_trade().id == old.id


async def test_a_planned_position_on_the_same_side_does_not_hold_it_back(rig, spk):  # noqa: F811
    r, _ = spk
    old = await enter(rig)
    t = await go(spk, ts=T0 + 2 * Q, price=old.fill_price)
    assert t.side == "LONG" and rig[1].active_trade().id == old.id
    assert t.risk_usdt == pytest.approx(5.0, abs=0.3)  # 1,5% dikurangi risiko posisi AI Perencana
    sent = next(x for x in rig[4].sent if x.startswith("Lonjakan LONG"))
    assert "Ukuran dikurangi: risiko 0.4" in sent and "dari 1%" in sent and "AI Perencana sedang berisiko" in sent


async def test_no_room_left_refuses_the_entry(rig, spk):  # noqa: F811
    r, broker = spk
    save(r, combined_risk_pct=1.0)
    old = await enter(rig)
    assert await go(spk, ts=T0 + 2 * Q, price=old.fill_price) is None
    refused = [d for k, d in rig[5].msgs if k == "activity" and d.get("guard_reason") == "combined_risk"]
    assert len(refused) == 1 and refused[0]["account"] == "SPK" and "AI Perencana sedang berisiko 1.0" in refused[0]["text"]


async def test_a_stop_at_the_entry_gives_the_room_back(rig, spk):  # noqa: F811
    old = await enter(rig)
    rig[1].set_sl(old.id, old.fill_price, T0 + Q + 60, "Position Manager")
    assert (await go(spk, ts=T0 + 2 * Q, price=old.fill_price + 300)).risk_usdt == pytest.approx(10.0)


async def test_a_failed_entry_after_the_close_still_reports_the_close(rig, spk, monkeypatch):  # noqa: F811
    r, broker = spk
    old = await enter(rig, SHORT)

    def broken(*a, **kw):
        raise OSError("db")
    monkeypatch.setattr(broker, "open", broken)
    with pytest.raises(OSError):
        await go(spk, ts=T0 + 2 * Q, price=old.fill_price)
    assert "ditutup, melawan lonjakan" in rig[4].sent[-2]
    assert rig[4].sent[-1].startswith("Lonjakan LONG: entry gagal setelah posisi lawan ditutup")


# ---- a spike trade AI Perencana still has from before the split ------------------------------------
def legacy(rig, side="LONG", ts=T0 - 3600):  # noqa: F811
    from bot.position_sizer import SizedOrder
    d = 1 if side == "LONG" else -1
    return rig[1].open(SizedOrder(side, "MARKET", PRICE, PRICE - d * 800, PRICE, 0.0125, 2, PRICE - d * 40_000, 10.0),
                       "SPIKE", 72, ts, price=PRICE, trail=True)


async def test_the_old_trade_is_still_trailed_by_ai_perencana(rig, spk):  # noqa: F811
    planner, aip, ag, pm, *_ = rig
    t = legacy(rig)
    await planner.on_tick(PRICE + 3000, T0 + 60)
    await planner.on_tick(PRICE + 2000, T0 + 120)  # gerak darurat
    await planner.on_hour_trail(T0 + 200)
    await planner.on_15m_close([], T0 + 208, PRICE + 2000)
    assert aip.active_trade().sl_current == t.sl_initial and ag.calls == [] and pm.calls == []
    await planner.on_5m_trail(T0 + 300)
    assert aip.active_trade().sl_current == pytest.approx(PRICE + 3000 - 2 * (t.fill_price - t.sl_initial))


async def test_lonjakan_waits_for_the_old_trade_unless_the_spike_is_against_it(rig, spk):  # noqa: F811
    r, broker = spk
    t = legacy(rig)
    assert await go(spk) is None and rig[1].active_trade().id == t.id
    new = await go(spk, "DOWN", ts=T0 + Q)
    assert new.side == "SHORT" and rig[1].active_trade() is None and reload(r, t.id).exit_reason == "SPIKE_FLIP"


async def test_the_check_is_remembered(spk):
    r, _ = spk
    assert not r.missed_15m(T0 + 8)  # belum pernah berjalan: tidak ada yang terlewat
    await r.on_15m_close(T0 + 8, PRICE)
    assert not r.missed_15m(T0 + 100) and r.missed_15m(T0 + Q)
    with r.session_factory() as s:
        assert get_state(s, "spike_15m_ts") == T0


async def test_the_planned_position_stays_when_lonjakans_own_closing_loss_reaches_a_limit(rig, spk):  # noqa: F811
    """Both accounts are against the spike: Lonjakan closes its own first, and only then the one of AI Perencana."""
    r, broker = spk
    save(r, spike_max_losing_streak=1)
    planned = await enter(rig, LONG)
    own = await go(spk, "UP", ts=T0 + 2 * Q, price=planned.fill_price)
    assert await go(spk, "DOWN", ts=T0 + 3 * Q, price=planned.fill_price - 100) is None
    assert reload(r, own.id).exit_reason == "SPIKE_FLIP" and rig[1].active_trade().id == planned.id


async def test_both_positions_against_a_spike_are_closed_when_lonjakan_may_enter(rig, spk):  # noqa: F811
    r, _ = spk
    planned = await enter(rig, LONG)
    own = await go(spk, "UP", ts=T0 + 2 * Q, price=planned.fill_price)
    t = await go(spk, "DOWN", ts=T0 + 3 * Q, price=planned.fill_price - 100)
    assert t.side == "SHORT" and [reload(r, x.id).exit_reason for x in (own, planned)] == ["SPIKE_FLIP"] * 2


async def test_a_limit_below_the_own_risk_does_not_blame_the_other_account(rig, spk):  # noqa: F811
    r, _ = spk
    with r.session_factory() as s:  # tersimpan sebelum batas gabungan ada
        s.add(Setting(key="planner_risk_pct", value="3.0"))
        s.commit()
    await enter(rig, LONG)
    sent = next(x for x in rig[4].sent if "Ukuran dikurangi" in x)
    assert "risiko 1.50% dari 3%. Batas gabungan 1.5%." in sent and "sedang berisiko" not in sent


# ---- signals that were not followed, for the report of rallies and crashes ---------------------------
def skipped(r):
    with r.session_factory() as s:
        return [tuple(x[:3]) for x in get_state(s, "spike_skipped") or []]


async def test_a_refused_signal_is_remembered_with_its_reason(rig, spk):  # noqa: F811
    r, _ = spk
    save(r, combined_risk_pct=1.0)
    old = await enter(rig)
    await go(spk, ts=T0 + 2 * Q, price=old.fill_price)
    assert skipped(r) == [(T0 + 2 * Q, "LONG", "combined_risk")]
    with r.session_factory() as s:
        assert "AI Perencana sedang berisiko" in get_state(s, "spike_skipped")[0][3]


async def test_a_late_signal_is_remembered(spk):
    r, _ = spk
    r.market.spiked = spike()
    await r.on_tick(PRICE, T0 + 599)
    await r.on_15m_close(T0 + 600, PRICE)
    assert skipped(r) == [(T0, "LONG", "late")]


async def test_a_signal_inside_the_gap_is_remembered_once(spk):
    r, broker = spk
    t = await go(spk)
    broker.close(t.id, PRICE, T0 + 60)
    for i in (1, 2, 3):
        assert await go(spk, ts=T0 + i * Q) is None
    assert skipped(r) == [(T0 + Q, "LONG", "gap")]


async def test_a_followed_signal_leaves_no_skip(spk):
    assert await go(spk) is not None and skipped(spk[0]) == []


async def test_a_skip_that_cannot_be_saved_does_not_stop_the_check(spk, monkeypatch):
    r, _ = spk
    save(r, spike_max_entries=1)
    t = await go(spk)
    spk[1].close(t.id, PRICE, T0 + 60)
    real = follow.set_state

    def broken(s, key, value):
        if key == follow.SKIPPED:
            raise OSError("db")
        real(s, key, value)
    monkeypatch.setattr(follow, "set_state", broken)
    assert await go(spk, "DOWN", ts=T0 + Q) is None
    assert any(k == "activity" and d.get("guard_reason") == "max_entries" for k, d in r.hub.msgs)


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
async def test_a_breakout_held_back_by_an_old_trade_is_remembered(rig, spk, side):  # noqa: F811
    from tests.test_volume_entry import broke
    r, _ = spk
    old = legacy(rig, side)
    r.market.broke = broke(ts=T0)
    await r.on_tick(PRICE, T0 + 7)
    await r.on_15m_close(T0 + 8, PRICE)
    with r.session_factory() as s:
        (row,) = get_state(s, "spike_skipped")
    assert row[1:] == ["LONG", "old_trade", f"posisi lama AI Perencana #{old.id} masih terbuka"]
