import json
from datetime import datetime, timezone

import pytest

from bot.ai.prompts import build_entry_prompt, build_manage_prompt
from bot.backtest.data import load_data
from bot.backtest.rule_llm import RuleLLM
from bot.market.levels import check_sl_level
from bot.backtest.rules import R1_DEFAULT, build_proposal
from bot.engine.runner import N_1D, N_1H, N_4H
from bot.market.context import build_market_context
from bot.market.types import Funding
from bot.replay.data import DataMissing

H = 3600


@pytest.fixture(scope="module")
def data():
    try:
        return load_data()
    except DataMissing as e:
        pytest.skip(str(e))


def _closed(bars, now, n):
    k = bars.last_closed(now)
    return [bars.candle(i) for i in range(max(0, k - n + 1), k + 1)]


def _context(d, now, price):
    return build_market_context(_closed(d.c1h, now, N_1H), _closed(d.c4h, now, N_4H), _closed(d.c1d, now, N_1D),
                                price, now, Funding(0.0001, now + H), [])


def _first_signal(d, start):
    now = start
    while True:
        now += H
        price = d.c5m.close[d.c5m.last_closed(now)]
        prop = build_proposal(d, now, price, R1_DEFAULT)
        if prop is not None:
            return now, price, prop


async def test_rule_llm_entry_matches_simulator(data):
    now, price, prop = _first_signal(data, int(datetime(2022, 3, 1, tzinfo=timezone.utc).timestamp()))
    system, user = build_entry_prompt(_context(data, now, price), {"risk_rules": {}}, "ENTRY")
    ans = json.loads((await RuleLLM(R1_DEFAULT).chat("rules", system, user)).text)
    assert ans["action"] == prop.side
    assert ans["entry"] == pytest.approx(prop.entry, abs=0.2)
    assert ans["stop_loss"] == pytest.approx(prop.stop_loss, abs=1.0)
    assert ans["take_profit"] == pytest.approx(prop.take_profit, abs=3.0)
    ctx = _context(data, now, price)  # tanpa level yang sah, semua entry R1 di replay akan ditolak
    assert check_sl_level(ans["action"], ans["entry"], ans["stop_loss"], ans["sl_level"], ans["sl_level_price"],
                          ctx, ctx["indicators"]["atr14_1h"]) is None


async def test_rule_llm_reentry_is_no_trade(data):
    now, price, _ = _first_signal(data, int(datetime(2022, 3, 1, tzinfo=timezone.utc).timestamp()))
    system, user = build_entry_prompt(_context(data, now, price), {}, "REENTRY", {"side": "LONG"})
    assert json.loads((await RuleLLM(R1_DEFAULT).chat("rules", system, user)).text)["action"] == "NO_TRADE"


def _pos(price, sl_current=99_000.0, tp=102_000.0, rng=None):
    return {"side": "LONG", "category": "FIRST", "entry": 100_000.0, "sl_initial": 99_000.0,
            "sl_current": sl_current, "tp": tp, "r_now": 0.0, "age_minutes": 60, "deadline_ts": 0,
            "partial_done": False, "price": price, "routine_tighten_sl_range": rng}


async def _manage(pos, trigger="HOUR_CLOSE", p=R1_DEFAULT):
    system, user = build_manage_prompt({"price": pos["price"]}, {}, pos, trigger)
    return json.loads((await RuleLLM(p).chat("rules", system, user)).text)


async def test_rule_llm_manage_actions():
    assert (await _manage(_pos(100_500)))["action"] == "HOLD"
    a = await _manage(_pos(101_000, rng=[100_510.0, 100_690.0]))
    assert a["action"] == "TIGHTEN_SL" and a["new_stop_loss"] == 100_510.0
    assert (await _manage(_pos(101_200, sl_current=100_510.0, rng=[100_610.0, 100_890.0])))["action"] == "HOLD"
    assert (await _manage(_pos(101_500, sl_current=100_510.0)))["action"] == "RELEASE_TP"
    assert (await _manage(_pos(101_900, sl_current=101_000.0, tp="trailing")))["action"] == "HOLD"


async def test_rule_llm_emergency_is_hold():
    assert (await _manage(_pos(101_500), trigger="EMERGENCY_MOVE"))["action"] == "HOLD"


@pytest.mark.slow
async def test_parity_one_window(data, tmp_path):
    from bot.backtest.parity import parity
    from bot.replay.windows import load_windows
    res = await parity(load_windows()[:1], R1_DEFAULT, tmp_path, data)
    w = res["windows"][0]
    assert w["replay"]["n"] >= 0 and w["sim"]["n"] >= 0
    assert "ok" in res["total"]
