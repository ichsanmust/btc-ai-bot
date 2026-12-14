"""Seed demo data for a local UI check: a login user, a few AI/T1 trades with events, AI decisions,
a counterfactual and a T1 stop arm, in the database named by DATABASE_URL.

    DATABASE_URL=sqlite:///data/demo.db DEMO_PASSWORD=... .venv/bin/python scripts/seed_demo.py

The password comes from DEMO_PASSWORD or an interactive prompt; it is never stored in the repo.
Refuses to run unless DATABASE_URL is SQLite with "demo" in its path (or --yes is given), and on a
database that already has trades. The open AI trade is real to the bot: once the
app runs, the Paper Broker manages it like any other position (SL/TP, time stop).
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.auth import set_password  # noqa: E402
from bot.config import get_env  # noqa: E402
from bot.db import make_engine, make_session_factory, run_migrations  # noqa: E402
from bot.market.feed import MarketFeed  # noqa: E402
from bot.models import Account, AIDecision, Counterfactual, Trade, TradeEvent  # noqa: E402
from bot.position_sizer import liquidation_price  # noqa: E402
from bot.settings_store import current_period, set_state  # noqa: E402

MMR = 0.004
RISK_USDT = 10.0
H = 3600


def live_price(base_url: str) -> float | None:
    async def fetch() -> float:
        return (await MarketFeed(base_url).ticker()).price
    try:
        return asyncio.run(fetch())
    except Exception as e:  # offline is fine: fall back to --price
        print(f"ticker unavailable ({type(e).__name__}); using --price", file=sys.stderr)
        return None


def is_demo_db(url: str) -> bool:
    """SQLite file whose path mentions "demo"; anything else needs --yes."""
    scheme, _, path = url.partition("://")
    return scheme.split("+")[0] == "sqlite" and "demo" in path.lower()


def decision(s, ts, agent, action, status, reason, trade_id=None, guard_reason=None, trigger="demo") -> AIDecision:
    parsed = {"action": action, "reason": reason} if status != "FAILED" else None
    d = AIDecision(ts=ts, role="ENTRY" if agent == "Entry Agent" else "MANAGE", agent=agent, trigger=trigger,
                   model="demo-model", prompt="(demo)", raw_response=json.dumps(parsed) if parsed else "timeout",
                   parsed=json.dumps(parsed) if parsed else None, action=action, status=status,
                   guard_reason=guard_reason, prompt_tokens=1200, completion_tokens=150, latency_ms=2100,
                   trade_id=trade_id)
    s.add(d)
    s.flush()
    return d


def trade(s, period_id, account, category, side, entry, sl, tp, created, reason="", leverage=3, **closed) -> Trade:
    qty = round(RISK_USDT / abs(entry - sl), 4)
    t = Trade(period_id=period_id, account=account, category=category, side=side, order_type="MARKET",
              status="OPEN", entry_price=entry, fill_price=entry, sl_initial=sl, sl_current=sl, tp_initial=tp, tp=tp,
              trail_active=False, qty=qty, qty_open=qty, leverage=leverage,
              liq_price=liquidation_price(side, entry, leverage, MMR), risk_usdt=RISK_USDT,
              max_hold_hours=168 if account == "T1" else 24, created_ts=created, filled_ts=created,
              deadline_ts=created + (168 if account == "T1" else 24) * H, fees_usdt=0.0, funding_usdt=0.0,
              realized_pnl_usdt=0.0, ai_reason=reason)
    s.add(t)
    s.flush()
    event(s, t, created, "FILLED", entry)
    if closed:
        r = closed["r"]
        t.status, t.closed_ts, t.exit_price, t.exit_reason = "CLOSED", closed["ts"], closed["exit"], closed["kind"]
        t.qty_open, t.r_multiple, t.realized_pnl_usdt = 0.0, r, r * RISK_USDT
        t.fees_usdt = round(qty * entry * 0.0004, 4)
    return t


def event(s, t, ts, kind, price, actor="Paper Broker", decision_id=None, **detail) -> None:
    s.add(TradeEvent(trade_id=t.id, ts=ts, kind=kind, actor=actor, price=price, detail=json.dumps(detail),
                     decision_id=decision_id))


def close_event(s, t) -> None:
    event(s, t, t.closed_ts, t.exit_reason, t.exit_price, pnl=t.realized_pnl_usdt, r=t.r_multiple)


def seed(s, p: float, now: int) -> None:
    pid = current_period(s).id

    # 1. AI LONG FIRST, TP hit
    d = decision(s, now - 40 * H, "Entry Agent", "LONG", "ACCEPTED",
                 "Pullback ke EMA20 1h searah trend 4h, SL di bawah low sesi Asia.")
    t = trade(s, pid, "AI", "FIRST", "LONG", p * 0.985, p * 0.977, p * 0.997, now - 40 * H,
              "Pullback ke EMA20 1h searah trend 4h, SL di bawah low sesi Asia.",
              r=1.48, ts=now - 34 * H, exit=p * 0.997, kind="TP")
    d.trade_id, t.entry_decision_id = t.id, d.id
    close_event(s, t)

    # 2. AI SHORT FIRST, SL hit; a Position Manager HOLD on the way
    d = decision(s, now - 28 * H, "Entry Agent", "SHORT", "ACCEPTED",
                 "Gagal menembus high hari sebelumnya, funding positif tinggi.")
    t = trade(s, pid, "AI", "FIRST", "SHORT", p * 0.99, p * 0.996, p * 0.978, now - 28 * H,
              "Gagal menembus high hari sebelumnya, funding positif tinggi.",
              r=-1.02, ts=now - 25 * H, exit=p * 0.996, kind="SL")
    d.trade_id, t.entry_decision_id = t.id, d.id
    decision(s, now - 27 * H, "Position Manager", "HOLD", "ACCEPTED", "Struktur 15m masih lower-high.", t.id)
    close_event(s, t)

    # 3. AI LONG REENTRY: SL tightened, TP released, trailing exit
    d = decision(s, now - 20 * H, "Entry Agent", "LONG", "ACCEPTED", "Reclaim level 1h setelah stop-out, OI naik.")
    t = trade(s, pid, "AI", "REENTRY", "LONG", p * 0.992, p * 0.986, p * 1.004, now - 20 * H,
              "Reclaim level 1h setelah stop-out, OI naik.", r=2.4, ts=now - 12 * H, exit=p * 1.0064, kind="TRAIL")
    d.trade_id, t.entry_decision_id = t.id, d.id
    pm = decision(s, now - 17 * H, "Position Manager", "TIGHTEN_SL", "ACCEPTED", "Kunci impas setelah +1R.", t.id)
    event(s, t, now - 17 * H, "SL_MOVED", p * 0.992, "Position Manager", pm.id, old=p * 0.986, new=p * 0.992)
    pm = decision(s, now - 15 * H, "Position Manager", "RELEASE_TP", "ACCEPTED",
                  "Momentum kuat menembus high sesi, volume di atas rata-rata.", t.id)
    event(s, t, now - 15 * H, "TP_RELEASED", p * 1.003, "Position Manager", pm.id)
    event(s, t, now - 14 * H, "SL_MOVED", p * 0.999, "Trailing Stop", old=p * 0.992, new=p * 0.999)
    t.tp, t.trail_active, t.sl_current = None, True, p * 1.0064
    close_event(s, t)
    s.add(Counterfactual(trade_id=t.id, first_action="TIGHTEN_SL", first_action_ts=now - 17 * H,
                         actual_r=2.4, hold_r=1.98, resolved=True))

    # decisions without a trade
    decision(s, now - 9 * H, "Entry Agent", "LONG", "REJECTED", "Breakout kecil di atas range Asia.",
             guard_reason="R:R 1.2 < 1.5")
    decision(s, now - 7 * H, "Entry Agent", "NO_TRADE", "NO_ACTION", "Harga di tengah range, tidak ada setup.")
    decision(s, now - 5 * H, "Entry Agent", "NO_TRADE", "FAILED", "")

    # 4. AI LONG FIRST, still open
    d = decision(s, now - 3 * H, "Entry Agent", "LONG", "ACCEPTED", "Higher-low 1h di atas VWAP, SL di bawah swing.")
    t = trade(s, pid, "AI", "FIRST", "LONG", p * 0.997, p * 0.987, p * 1.017, now - 3 * H,
              "Higher-low 1h di atas VWAP, SL di bawah swing.")
    d.trade_id, t.entry_decision_id = t.id, d.id
    decision(s, now - 1 * H, "Position Manager", "HOLD", "ACCEPTED", "Struktur 1h masih higher-low.", t.id)

    # T1 Baseline: one closed trade, stops armed now
    t = trade(s, pid, "T1", "T1", "LONG", p * 0.97, p * 0.955, p * 1.045, now - 46 * H, leverage=2,
              r=1.95, ts=now - 30 * H, exit=p * 0.999, kind="TP")
    close_event(s, t)
    set_state(s, "t1_arm", {"hi": round(p * 1.03, 1), "lo": round(p * 0.96, 1), "risk": round(p * 0.012, 1),
                            "sig_ts": now - now % (4 * H)})

    for name in ("AI", "T1"):
        acct = s.get(Account, name)
        acct.balance += sum(x.realized_pnl_usdt - x.fees_usdt for x in
                            s.query(Trade).filter(Trade.account == name, Trade.status == "CLOSED"))
    s.commit()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--username", default=os.environ.get("DEMO_USERNAME", "demo"))
    ap.add_argument("--price", type=float, default=None, help="BTC price to build levels around (default: live)")
    ap.add_argument("--yes", action="store_true", help="seed even if DATABASE_URL is not a SQLite demo db")
    args = ap.parse_args(argv)

    env = get_env()
    if not args.yes and not is_demo_db(env.database_url):
        print(f"DATABASE_URL ({env.database_url.split('://')[0]}) is not a SQLite db with 'demo' in its path; "
              "refusing to seed (pass --yes to override)", file=sys.stderr)
        return 1
    pw = os.environ.get("DEMO_PASSWORD") or getpass.getpass(f"Password for {args.username}: ")
    run_migrations(env.database_url)
    engine = make_engine(env.database_url)
    try:
        with make_session_factory(engine)() as s:
            if s.query(Trade).count():
                print("database already has trades; refusing to seed", file=sys.stderr)
                return 1
            now = int(time.time())
            set_password(s, args.username, pw, now)
            price = args.price or live_price(env.mexc_base_url) or 100_000.0
            seed(s, price, now)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"seeded demo data around {price:,.1f} and user {args.username!r} in {env.database_url.split('://')[0]} db")
    return 0


if __name__ == "__main__":
    sys.exit(main())
