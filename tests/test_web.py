import asyncio
import json
import re
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

from bot.auth import COOKIE_NAME, set_password
from bot.broker import FeeConfig, PaperBroker
from bot.config import Env
from bot.db import init_db, make_engine, make_session_factory
from bot.engine.ai_runner import AIRunner
from bot.engine.follow import FollowRunner
from bot.engine.planner import PlannerRunner
from bot.engine.runner import BotRunner, LiveMarketView
from bot.engine.scenario import Scenario
from bot.engine.t1_baseline import T1Baseline
from bot.events import EventHub
from bot.models import Trade, TradeEvent, Account, AIDecision, Counterfactual, EquitySnapshot, PaperPeriod, PlanScenario, ReportMove, UserSession
from bot.settings_store import save_settings, set_state
from bot.timeutil import fmt_wib
from bot.web import api
from bot.web import ws as ws_mod
from bot.web.app import STATIC, create_app
from tests.conftest import NOW
from tests.test_ai_runner import FakeAgent, FakeMarket, FakePM, RecNotifier
from tests.test_planner import LONG, PlanMarket
from tests.test_runner import FakeFeed, RecAI, flat, order

PW = "correct-horse-battery"
ORIGIN = {"Origin": "http://testserver"}
SECRETS = {"nanogpt_api_key": "sk-nano-SECRET-123", "telegram_bot_token": "999:TG-SECRET-TOKEN",
           "telegram_chat_id": "-100777SECRETCHAT", "database_url": "mysql+pymysql://u:DBPASS-SECRET@h/db"}
FEES = FeeConfig(0.02, 0.0, 0.02)


@pytest.fixture
def sf():
    # sync endpoints run in a threadpool, so the shared SQLite connection must allow it
    engine = make_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    init_db(engine, NOW)
    f = make_session_factory(engine)
    with f() as s:
        set_password(s, "owner", PW, 0)
    return f


class Rig:
    def __init__(self, sf):
        self.env = Env(_env_file=None, cookie_secure=False, **SECRETS)
        self.hub = EventHub()
        self.feed = FakeFeed()
        market = LiveMarketView(self.feed, sf)
        self.ai_broker = PaperBroker("AI", sf, FEES)
        self.t1_broker = PaperBroker("T1", sf, FEES)
        notifier = RecNotifier()
        t1 = T1Baseline(sf, self.t1_broker, notifier, self.hub, lambda: market.mmr, self.env)
        self.runner = BotRunner(self.env, sf, self.feed, market, RecAI(), t1, self.ai_broker, self.t1_broker,
                                notifier, self.hub)
        self.app = create_app(sf, self.runner, self.hub, self.feed, self.env)
        self.client = TestClient(self.app, base_url="http://testserver", follow_redirects=False)


@pytest.fixture
def rig(sf):
    return Rig(sf)


def login(client):
    r = client.post("/api/login", json={"username": "owner", "password": PW}, headers=ORIGIN)
    assert r.status_code == 200
    return r


def test_health_public(rig, sf):
    r = rig.client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["db"] is True and body["status"] == "degraded"  # loops not started, no tick yet
    assert {"feed_connected", "last_tick_age_s", "loops_ok"} <= set(body)

    def broken():
        raise RuntimeError("db down")

    app = create_app(broken, None, EventHub(), None, Env(_env_file=None, cookie_secure=False))
    r = TestClient(app).get("/api/health")
    assert r.status_code == 503 and r.json()["db"] is False and r.json()["status"] == "degraded"

    class BadRunner:
        def health(self):
            raise RuntimeError("boom")

    app = create_app(sf, BadRunner(), EventHub(), None, Env(_env_file=None, cookie_secure=False))
    r = TestClient(app).get("/api/health")
    assert r.status_code == 200 and r.json()["db"] is True and r.json()["status"] == "degraded"


def test_state_shape(rig, sf):
    assert rig.client.get("/api/state").status_code == 401
    login(rig.client)
    rig.ai_broker.open(order(), "FIRST", 24, NOW + 60, price=100_000.0)
    set_state(sf(), "t1_arm", {"hi": 101_000.0, "lo": 99_000.0, "risk": 800.0, "sig_ts": NOW})
    rig.runner.price = 100_500.0
    st = rig.client.get("/api/state").json()
    assert set(st) == {"bot_enabled", "price", "feed_connected", "accounts", "period", "positions", "t1_arm",
                       "t1l_arm", "brakes", "planner", "spike"}
    assert st["bot_enabled"] is True and st["price"] == 100_500.0 and st["feed_connected"] is False
    zero = {"balance": 1000.0, "start": 1000.0, "inflow": 0.0, "outflow": 0.0, "fees": 0.0, "funding": 0.0,
            "closed": 0}
    assert st["accounts"] == {"AI": zero, "AIP": zero, "SPK": zero, "T1": zero, "T1L": zero}
    assert st["period"]["id"] == 1 and st["period"]["started_ts"] == NOW
    ai = st["positions"]["AI"]
    assert ai["status"] == "OPEN" and ai["side"] == "LONG" and ai["unrealized_r"] > 0
    assert ai["realized_pnl_usdt"] is None  # not net until CLOSED
    assert st["positions"]["T1"] is None and st["positions"]["T1L"] is None and st["positions"]["AIP"] is None
    assert st["planner"] == {"enabled": False, "switched_on": False, "scenarios": [],
                             "version": {"number": 1, "started_ts": None, "trades": 0}}
    assert st["t1_arm"] == {"hi": 101_000.0, "lo": 99_000.0, "risk": 800.0, "sig_ts": NOW}
    assert st["spike"] == {"enabled": False, "switched_on": False, "version": {"number": 1, "started_ts": None, "trades": 0}}
    assert st["positions"]["SPK"] is None and set(st["brakes"]) == {"AI", "AIP", "SPK"}
    p = st["brakes"]["AIP"]
    assert (p["max_entries"], p["max_losing_streak"]) == (4, 3) and "stopped" not in p
    b = st["brakes"]["AI"]
    assert (b["max_entries"], b["max_losing_streak"], b["max_daily_loss_pct"]) == (5, 3, 5.0)
    assert b["losing_streak"] == 0 and b["realized_today_pct"] == 0.0
    assert b["reset_ts"] > time.time() and (b["reset_ts"] + 7 * 3600) % 86400 == 0


def test_candles_proxied_and_cached(rig, monkeypatch):
    login(rig.client)
    t0 = NOW // 60 * 60
    rig.feed.candles["Min1"] = flat("Min1", t0 - 3000 * 60, t0 + 600)
    clock = [t0 + 610]
    monkeypatch.setattr(api, "_now", lambda: clock[0])
    q = {"tf": "1m", "start": t0, "end": t0 + 590}
    r = rig.client.get("/api/candles", params=q)
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 10 and set(body[0]) == {"time", "open", "high", "low", "close", "volume"}
    assert body[0]["time"] == t0
    assert rig.client.get("/api/candles", params=q).json() == body
    assert len(rig.feed.requests) == 1  # cached
    clock[0] += 31
    rig.client.get("/api/candles", params=q)
    assert len(rig.feed.requests) == 2  # expired after 30s
    big = rig.client.get("/api/candles", params={"tf": "1m", "start": t0 - 3000 * 60, "end": t0}).json()
    assert len(big) == 1500 and big[-1]["time"] == t0
    few = rig.client.get("/api/candles", params={"tf": "1m", "end": t0, "limit": 25}).json()
    assert len(few) == 25 and few == big[-25:]
    assert rig.client.get("/api/candles", params={"tf": "1w"}).status_code == 422
    assert rig.client.get("/api/candles", params={"tf": "1d"}).status_code == 200
    assert rig.client.get("/api/candles", params={"tf": "5m"}).status_code == 200


def _decision(s, **kw):
    row = AIDecision(ts=kw.pop("ts", NOW), role=kw.pop("role", "ENTRY"), agent=kw.pop("agent", "Entry Agent"),
                     trigger="hour_close", model="m", prompt=kw.pop("prompt", "SYSTEM PROMPT TEXT"),
                     raw_response=kw.pop("raw_response", "{}"), parsed=kw.pop("parsed", None),
                     action=kw.pop("action", "NO_TRADE"), status=kw.pop("status", "NO_ACTION"), **kw)
    s.add(row)
    s.commit()
    return row


def test_trade_detail_hides_prompt(rig, sf):
    login(rig.client)
    with sf() as s:
        entry = _decision(s, action="LONG", status="ACCEPTED", raw_response="x" * 2000,
                          parsed=json.dumps({"action": "LONG", "reason": "breakout"}))
    t = rig.ai_broker.open(order(), "FIRST", 24, NOW + 100, decision_id=entry.id, price=100_000.0)
    with sf() as s:
        _decision(s, role="MANAGE", agent="Position Manager", action="HOLD", trade_id=t.id, ts=NOW + 3600)
        s.add(Counterfactual(trade_id=t.id, first_action="CLOSE_NOW", first_action_ts=NOW + 200))
        s.commit()
    rig.ai_broker.close(t.id, 100_300.0, NOW + 4000)
    r = rig.client.get(f"/api/trades/{t.id}")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"trade", "events", "decisions", "counterfactual"}
    assert body["trade"]["id"] == t.id and body["trade"]["realized_pnl_usdt"] is not None
    assert [e["kind"] for e in body["events"]] == ["FILLED", "AI_CLOSE"]
    assert [d["action"] for d in body["decisions"]] == ["LONG", "HOLD"]
    assert all("prompt" not in d for d in body["decisions"])
    assert len(body["decisions"][0]["raw_response"]) == 500
    assert body["decisions"][0]["parsed"]["reason"] == "breakout"
    assert "SYSTEM PROMPT TEXT" not in r.text
    assert body["counterfactual"]["first_action"] == "CLOSE_NOW"
    assert rig.client.get("/api/trades/9999").status_code == 404


def test_decisions_no_trade_filter(rig, sf):
    login(rig.client)
    with sf() as s:
        _decision(s, status="NO_ACTION", ts=NOW + 1)
        _decision(s, action="LONG", status="REJECTED", guard_reason="rr", ts=NOW + 2)
        _decision(s, action="FAILED", status="FAILED", ts=NOW + 3)
        _decision(s, action="LONG", status="ACCEPTED", ts=NOW + 4)
        _decision(s, role="MANAGE", agent="Position Manager", action="HOLD", status="NO_ACTION", ts=NOW + 5)
    d = rig.client.get("/api/decisions", params={"no_trade": "true"}).json()
    assert [x["status"] for x in d] == ["FAILED", "REJECTED", "NO_ACTION"]  # newest first
    assert all(x["agent"] == "Entry Agent" and "prompt" not in x for x in d)
    d = rig.client.get("/api/decisions", params={"no_trade": "true", "status": "REJECTED"}).json()
    assert [x["guard_reason"] for x in d] == ["rr"]
    d = rig.client.get("/api/decisions", params={"agent": "Position Manager"}).json()
    assert [x["action"] for x in d] == ["HOLD"]
    assert len(rig.client.get("/api/decisions").json()) == 5
    assert len(rig.client.get("/api/decisions", params={"limit": 2}).json()) == 2


def test_decisions_role_skipped_and_paging(rig, sf):
    login(rig.client)
    with sf() as s:
        a = _decision(s, ts=NOW + 1).id
        b = _decision(s, ts=NOW + 2, role="REENTRY").id
        skipped = _decision(s, ts=NOW + 3)
        skipped.model = "trend-filter"
        s.commit()
        skip = skipped.id
        c = _decision(s, ts=NOW + 4).id
    ids = lambda **p: [d["id"] for d in rig.client.get("/api/decisions", params=p).json()]  # noqa: E731
    assert ids() == [c, skip, b, a]
    assert ids(skipped="false") == [c, b, a]
    assert ids(role="REENTRY") == [b]
    assert ids(limit=2) == [c, skip] and ids(limit=2, before=skip) == [b, a] and ids(before=a) == []
    assert rig.client.get("/api/decisions", params={"before": 9999}).status_code == 404


def test_trades_paging(rig):
    login(rig.client)
    out = []
    for i in range(3):
        t = rig.ai_broker.open(order(), "FIRST", 24, NOW + 100 * i, price=100_000.0)
        rig.ai_broker.close(t.id, 100_500.0, NOW + 100 * i + 50)
        out.append(t.id)
    ids = lambda **p: [t["id"] for t in rig.client.get("/api/trades", params=p).json()]  # noqa: E731
    assert ids(limit=2) == [out[2], out[1]] and ids(limit=2, before=out[1]) == [out[0]]


def test_decision_detail_shows_everything(rig, sf):
    with sf() as s:
        d = _decision(s, raw_response="x" * 2000).id
    assert rig.client.get(f"/api/decisions/{d}").status_code == 401
    login(rig.client)
    body = rig.client.get(f"/api/decisions/{d}").json()
    assert body["raw_response"] == "x" * 2000 and body["prompt"] == "SYSTEM PROMPT TEXT"
    assert rig.client.get("/api/decisions/9999").status_code == 404


def test_equity_per_account(rig, sf):
    login(rig.client)
    with sf() as s:
        start = s.get(PaperPeriod, 1).started_ts
        for i in range(2500):
            s.add(EquitySnapshot(ts=start + 3600 * i, account="AI", balance=1000.0 + i, unrealized=5.0))
        s.add(EquitySnapshot(ts=start - 10, account="T1", balance=1.0))
        s.commit()
    eq = rig.client.get("/api/equity").json()
    assert set(eq) == {"AI", "AIP", "SPK", "T1", "T1L"} and eq["T1"] == []
    assert len(eq["AI"]) <= 1000 and eq["AI"][-1] == [start + 3600 * 2499, 3504.0]
    assert rig.client.get("/api/equity", params={"period": "all"}).json()["T1"] == [[start - 10, 1.0]]


def test_trades_and_activity(rig, sf):
    login(rig.client)
    a = rig.ai_broker.open(order(), "FIRST", 24, NOW + 100, price=100_000.0)
    rig.ai_broker.close(a.id, 100_500.0, NOW + 200)  # win
    b = rig.ai_broker.open(order(), "REENTRY", 24, NOW + 300, price=100_000.0)
    rig.ai_broker.close(b.id, 99_700.0, NOW + 400)  # loss
    c = rig.t1_broker.open(order(), "T1", 168, NOW + 500, price=100_000.0)  # open
    ids = lambda **p: [t["id"] for t in rig.client.get("/api/trades", params=p).json()]  # noqa: E731
    assert ids() == [c.id, b.id, a.id]
    assert ids(account="AI") == [b.id, a.id]
    assert ids(category="REENTRY") == [b.id]
    assert ids(outcome="win") == [a.id] and ids(outcome="loss") == [b.id]
    assert ids(start=NOW + 250, end=NOW + 450) == [b.id]
    assert ids(period=1, limit=1) == [c.id]
    assert ids(period=2) == []
    trades = rig.client.get("/api/trades").json()
    assert trades[0]["realized_pnl_usdt"] is None and trades[1]["realized_pnl_usdt"] < 0
    with sf() as s:
        _decision(s, action="NO_TRADE", parsed=json.dumps({"action": "NO_TRADE", "reason": "sepi"}), ts=NOW + 450)
    act = rig.client.get("/api/activity", params={"limit": 3}).json()
    assert [x["ts"] for x in act] == [NOW + 500, NOW + 450, NOW + 400]
    assert set(act[0]) == {"actor", "text", "ts", "level", "trade_id", "account"}
    assert [x["account"] for x in act] == ["T1", "AI", "AI"]
    assert act[1]["actor"] == "Entry Agent" and "sepi" in act[1]["text"]
    assert act[0]["trade_id"] == c.id


def test_settings_roundtrip_and_validation(rig):
    assert rig.client.get("/api/settings").status_code == 401
    login(rig.client)
    s = rig.client.get("/api/settings").json()
    assert s["risk_per_trade_pct"] == 1.0 and s["bot_enabled"] is True
    r = rig.client.post("/api/settings", json={"risk_per_trade_pct": 2, "bot_enabled": False}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["risk_per_trade_pct"] == 2.0
    s = rig.client.get("/api/settings").json()
    assert s["risk_per_trade_pct"] == 2.0 and s["bot_enabled"] is False
    r = rig.client.post("/api/settings", json={"risk_per_trade_pct": 50}, headers=ORIGIN)
    assert r.status_code == 422 and r.json()["detail"].startswith("risk_per_trade_pct: ")
    r = rig.client.post("/api/settings", json={"risk_per_trade_pct": 3},
                        headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert rig.client.get("/api/settings").json()["risk_per_trade_pct"] == 2.0


def test_env_settings_apply_without_restart(rig, sf):
    login(rig.client)
    rig.client.post("/api/settings", json={"taker_fee_pct": 0.08, "liq_buffer_pct": 0.5, "min_rr": 2,
                                           "mexc_base_url": "https://contract.mexc.fm", "mmr_fallback": 0.01,
                                           "binance_base_url": "https://api.binance.com/",
                                           "telegram_bot_token": "777:TOKEN-BARU-RAHASIA"}, headers=ORIGIN)
    assert rig.ai_broker.fees.taker_pct == rig.t1_broker.fees.taker_pct == 0.08
    assert FEES.taker_pct == 0.02 and rig.env.liq_buffer_pct == 0.5
    assert rig.runner.notifier.configured == ("777:TOKEN-BARU-RAHASIA", SECRETS["telegram_chat_id"])
    assert rig.env.binance_base_url == "https://api.binance.com"  # dibaca setiap kali meminta data
    assert rig.env.mexc_base_url == "https://contract.mexc.com" and rig.env.mmr_fallback == 0.004  # menunggu restart
    r = rig.client.get("/api/settings")
    s = r.json()
    assert s["mexc_base_url"] == "https://contract.mexc.fm" and s["mmr_fallback"] == 0.01 and s["min_rr"] == 2
    assert s["telegram_bot_token_set"] is True and "RAHASIA" not in r.text


def test_env_settings_rejected_together(rig):
    login(rig.client)
    for bad in ({"min_rr": 2, "taker_fee_pct": 5}, {"min_rr": 99, "taker_fee_pct": 0.08}):
        assert rig.client.post("/api/settings", json=bad, headers=ORIGIN).status_code == 422
    s = rig.client.get("/api/settings").json()
    assert s["min_rr"] == 1.5 and s["taker_fee_pct"] == 0.02 and rig.ai_broker.fees.taker_pct == 0.02


def test_new_period_always_waits_for_a_live_price(rig, monkeypatch):
    """Juga tanpa posisi: level T1 tidak boleh terisi di periode baru oleh harga sebelum tombol ditekan."""
    login(rig.client)

    async def silent():
        await asyncio.sleep(60)
    monkeypatch.setattr(rig.runner, "wait_price", silent)
    monkeypatch.setattr("bot.web.api.LIVE_PRICE_TIMEOUT_S", 0.05)
    r = rig.client.post("/api/periods", json={"number": 1}, headers=ORIGIN)
    assert r.status_code == 409 and "harga live" in r.json()["detail"]
    assert [p["id"] for p in rig.client.get("/api/periods").json()] == [1]


def test_new_period_ends_what_is_open(rig, sf):
    login(rig.client)
    assert rig.client.post("/api/periods", headers=ORIGIN).status_code == 422
    t = rig.t1_broker.open(order(), "T1", 168, NOW + 100, price=100_000.0)
    r = rig.client.post("/api/periods", json={"number": 1}, headers=ORIGIN)
    assert r.status_code == 409 and "harga live" in r.json()["detail"] and rig.t1_broker.active_trade().id == t.id
    rig.runner.price = 100_500.0
    r = rig.client.post("/api/periods", json={"number": 1}, headers=ORIGIN)
    assert r.status_code == 201 and r.json()["id"] == 2 and r.json()["versions"] == {}
    assert [(x["account"], x["kind"]) for x in r.json()["ended"]] == [("T1", "PERIOD_END")]
    [text] = rig.runner.notifier.sent
    assert text.startswith("Periode paper #2 dimulai") and f"T1 LONG #{t.id}: ditutup, +" in text
    r = rig.client.post("/api/periods", json={"number": 1}, headers=ORIGIN)  # tekan dua kali, atau halaman lama
    assert r.status_code == 409 and "periode #2" in r.json()["detail"]
    with sf() as s:
        assert s.get(Account, "T1").balance == 1000.0
    assert [p["id"] for p in rig.client.get("/api/periods").json()] == [2, 1]
    assert rig.client.get("/api/performance", params={"period": "current"}).json()["stats"]["T1"]["trades"] == 0
    assert rig.client.get("/api/performance", params={"period": "1"}).json()["stats"]["T1"]["trades"] == 1
    assert rig.client.get("/api/performance", params={"period": "all"}).json()["stats"]["T1"]["trades"] == 1
    assert rig.client.get("/api/performance", params={"period": "99"}).status_code == 404
    assert rig.client.get("/api/performance", params={"period": "x"}).status_code == 422


def test_login_logout_password_and_pages(rig, sf):
    c = rig.client
    assert c.get("/").status_code == 303 and c.get("/").headers["location"] == "/login"
    assert c.get("/login").status_code == 200
    r = c.post("/api/login", json={"username": "owner", "password": "wrong-password-x"}, headers=ORIGIN)
    assert r.status_code == 401
    assert c.post("/api/login", json={"username": "owner", "password": PW},
                  headers={"Origin": "http://evil.example"}).status_code == 403
    login(c)
    for page in ("/", "/audit", "/performance", "/settings"):
        assert c.get(page).status_code == 200
    r = c.post("/api/password", json={"old": "wrong-password-x", "new": "new-password-123"}, headers=ORIGIN)
    assert r.status_code == 400
    r = c.post("/api/password", json={"old": PW, "new": "short"}, headers=ORIGIN)
    assert r.status_code == 422
    r = c.post("/api/password", json={"old": PW, "new": "new-password-123"}, headers=ORIGIN)
    assert r.status_code == 200
    assert c.get("/api/state").status_code == 200  # own session kept
    assert c.post("/api/logout", headers=ORIGIN).status_code == 200
    assert c.get("/api/state").status_code == 401


def test_login_lock_per_address_over_http(rig):
    def attempt(ip, name, pw):
        c = TestClient(rig.app, base_url="http://testserver", client=(ip, 50000))
        return c.post("/api/login", json={"username": name, "password": pw}, headers=ORIGIN).status_code

    for ip, name in (("203.0.113.1", "owner"), ("203.0.113.2", "nobody")):
        assert [attempt(ip, name, "wrong-password-x") for _ in range(6)] == [401] * 5 + [429]
    assert attempt("203.0.113.1", "owner", PW) == 429
    assert attempt("198.51.100.7", "owner", PW) == 200


def test_clearing_telegram_token_applies_live(rig):
    login(rig.client)
    r = rig.client.post("/api/settings", json={"telegram_bot_token": None}, headers=ORIGIN)
    assert r.status_code == 200
    assert r.json()["telegram_bot_token_set"] is False and r.json()["telegram_chat_id_set"] is True
    assert rig.runner.notifier.configured == ("", SECRETS["telegram_chat_id"])


def test_no_secrets_in_responses(rig):
    login(rig.client)
    for path in ("/api/state", "/api/settings", "/api/health"):
        r = rig.client.get(path)
        assert r.status_code == 200
        for value in SECRETS.values():
            assert value not in r.text, path
        assert "DBPASS" not in r.text


def test_ws_requires_session(rig):
    with pytest.raises(WebSocketDisconnect) as e:
        with rig.client.websocket_connect("/ws") as ws:
            ws.receive_json()
    assert e.value.code == 4401
    rig.client.cookies.set(COOKIE_NAME, "forged")
    with pytest.raises(WebSocketDisconnect) as e:
        with rig.client.websocket_connect("/ws") as ws:
            ws.receive_json()
    assert e.value.code == 4401


@pytest.mark.parametrize("end", ["logout", "password", "expired"])
def test_ws_closes_when_session_ends(sf, monkeypatch, end):
    monkeypatch.setattr(ws_mod, "SESSION_CHECK_S", 0.05)
    hub = EventHub()
    app = create_app(sf, LifeRunner(), hub, None, Env(_env_file=None, cookie_secure=False))
    with TestClient(app, base_url="http://testserver") as client:
        login(client)
        with client.websocket_connect("/ws", headers=ORIGIN) as ws:
            assert ws.receive_json()["type"] == "status"
            if end == "logout":
                assert client.post("/api/logout", headers=ORIGIN).status_code == 200
            elif end == "expired":
                with sf() as s:
                    s.query(UserSession).update({"expires_ts": 1})
                    s.commit()
            else:  # diganti dari perangkat lain
                with sf() as s:
                    set_password(s, "owner", "new-password-123", NOW)
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
            assert e.value.code == 4401
    assert hub._subs == set()


def test_ws_survives_a_failed_session_check(sf, monkeypatch):
    monkeypatch.setattr(ws_mod, "SESSION_CHECK_S", 0.02)
    hub = EventHub()
    app = create_app(sf, LifeRunner(), hub, None, Env(_env_file=None, cookie_secure=False))
    with TestClient(app, base_url="http://testserver") as client:
        login(client)
        with client.websocket_connect("/ws", headers=ORIGIN) as ws:
            ws.receive_json()

            def broken(*a):
                raise RuntimeError("db gone")

            with monkeypatch.context() as m:
                m.setattr(ws_mod, "user_for_token", broken)
                time.sleep(0.1)
            client.portal.call(hub.publish, "tick", {"price": 1.0, "ts": NOW})
            assert ws.receive_json()["type"] == "tick"
            client.post("/api/logout", headers=ORIGIN)  # pengecekan tetap jalan setelah sempat gagal
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
            assert e.value.code == 4401


class LifeRunner:
    def __init__(self):
        self.calls: list[str] = []
        self.price = None

    async def start(self):
        self.calls.append("start")

    async def stop(self):
        self.calls.append("stop")

    def health(self):
        return {"status": "ok", "db": True, "feed_connected": True, "last_tick_age_s": 1, "loops_ok": True}


def test_ws_forwards_hub_messages(sf):
    hub, runner = EventHub(), LifeRunner()
    app = create_app(sf, runner, hub, None, Env(_env_file=None, cookie_secure=False))
    with TestClient(app, base_url="http://testserver") as client:
        assert runner.calls == ["start"]
        login(client)
        with client.websocket_connect("/ws", headers=ORIGIN) as ws:
            first = ws.receive_json()
            assert first["type"] == "status" and first["data"]["loops_ok"] is True
            client.portal.call(hub.publish, "tick", {"price": 100_000.0, "ts": NOW})
            client.portal.call(hub.publish, "position", {"account": "AI", "trade": None})
            assert ws.receive_json() == {"type": "tick", "data": {"price": 100_000.0, "ts": NOW}}
            assert ws.receive_json() == {"type": "position", "data": {"account": "AI", "trade": None}}
        with pytest.raises(WebSocketDisconnect) as e:
            with client.websocket_connect("/ws", headers={"Origin": "http://evil.example"}) as ws:
                ws.receive_json()
        assert e.value.code == 4403
    assert runner.calls == ["start", "stop"]
    assert hub._subs == set()  # unsubscribed on disconnect


def test_main_runs_uvicorn_single_worker(monkeypatch, tmp_path, caplog):
    import bot.__main__ as main_mod

    assert Env(_env_file=None).app_host == "127.0.0.1"
    env = Env(_env_file=None, database_url=f"sqlite:///{tmp_path}/m.db", app_port=8123)
    monkeypatch.setattr("bot.__main__.require_mysql", lambda u: u)  # tes memakai SQLite sementara
    seen = {}
    monkeypatch.setattr(main_mod, "get_env", lambda: env)
    monkeypatch.setattr(main_mod.uvicorn, "run", lambda app, **kw: seen.update(app=app, **kw))
    with caplog.at_level("WARNING"):
        main_mod.main()
    assert seen["host"] == "127.0.0.1" and seen["port"] == 8123 and seen["workers"] == 1
    assert seen["proxy_headers"] is True and seen["forwarded_allow_ips"] == "127.0.0.1"
    assert isinstance(seen["app"].state.runner, BotRunner)
    assert "python -m bot.cli set-password" in caplog.text


def test_ui_pages_and_assets_served(rig):
    c = rig.client
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    r = c.get("/login")
    assert r.status_code == 200 and 'id="login-form"' in r.text
    r = c.get("/static/vendor/lightweight-charts.standalone.production.js")
    assert r.status_code == 200 and "LightweightCharts" in r.text
    for name in ("app.css", "shell.js", "chart.js", "dashboard.js", "labels.js", "status-card.js", "audit.js", "performance.js",
                 "settings.js", "setting-fields.js", "process.js", "process-logic.js", "info.js"):
        assert c.get(f"/static/{name}").status_code == 200, name
    pages = {"/audit": ("/static/audit.js", 'id="trades"'),
             "/performance": ("/static/performance.js", 'id="curve"'),
             "/settings": ("/static/settings.js", 'id="settings-form"'),
             "/process": ("/static/process.js", 'id="scene"', 'id="stages"', 'id="events"', 'id="rules"')}
    for page in pages:
        r = c.get(page)
        assert r.status_code == 303 and r.headers["location"] == "/login", page
    login(c)
    r = c.get("/")
    assert r.status_code == 200 and "/static/dashboard.js" in r.text and 'id="chart"' in r.text
    for page, markers in pages.items():
        r = c.get(page)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/html"), page
        for marker in markers:
            assert marker in r.text, (page, marker)


def test_connection_tests_need_login_and_origin(rig):
    for path in ("/api/test/telegram", "/api/llm/1/test"):
        assert rig.client.post(path, headers=ORIGIN).status_code == 401
    login(rig.client)
    for path in ("/api/test/telegram", "/api/llm/1/test"):
        assert rig.client.post(path, headers={"Origin": "http://evil.example"}).status_code == 403


def test_telegram_test_uses_env_and_never_returns_secrets(rig, monkeypatch):
    seen = {}

    async def fake(token, chat_id, http=None):
        seen.update(token=token, chat_id=chat_id)
        return {"ok": True, "detail": "Pesan tes terkirim ke Telegram."}
    monkeypatch.setattr(api.diagnostics, "check_telegram", fake)
    login(rig.client)
    r = rig.client.post("/api/test/telegram", headers=ORIGIN)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert seen == {"token": SECRETS["telegram_bot_token"], "chat_id": SECRETS["telegram_chat_id"]}
    assert not any(v in r.text for v in SECRETS.values())


CONN = {"name": "DeepInfra - Qwen", "kind": "openai", "base_url": "https://api.deepinfra.com/v1/openai",
        "model": "Qwen/Q", "thinking": "off", "api_key": "di-SECRET-456"}


def test_llm_connections_crud_and_activation(rig, sf, monkeypatch):
    c = rig.client
    assert c.get("/api/llm").status_code == 401
    login(c)
    assert c.get("/api/llm").json() == []
    assert c.post("/api/llm", json=CONN, headers={"Origin": "http://evil.example"}).status_code == 403
    r = c.post("/api/llm", json=CONN, headers=ORIGIN)
    assert r.status_code == 201 and "SECRET" not in r.text
    (a,) = r.json()
    assert a["active"] is False and a["key_ok"] is True and a["base_url"].endswith("/v1/openai/chat/completions")
    r = c.post("/api/llm", json={**CONN, "name": "Claude", "kind": "anthropic", "model": "claude-haiku-5-5",
                                 "base_url": "https://api.anthropic.com"}, headers=ORIGIN)
    b = r.json()[1]
    r = c.post(f"/api/llm/{a['id']}/activate", headers=ORIGIN)
    assert [x["active"] for x in r.json()] == [True, False]
    assert c.get("/api/settings").json()["llm_model"] == "Qwen/Q"
    assert c.delete(f"/api/llm/{a['id']}", headers=ORIGIN).status_code == 422  # sedang dipakai
    body = {k: v for k, v in CONN.items() if k != "api_key"}
    assert c.put(f"/api/llm/{a['id']}", json={**body, "model": "Qwen/R"}, headers=ORIGIN).status_code == 200
    assert c.get("/api/settings").json()["llm_model"] == "Qwen/R"
    r = c.put(f"/api/llm/{a['id']}", json={**body, "name": "claude"}, headers=ORIGIN)
    assert r.status_code == 422 and r.json()["detail"].startswith("name: ")
    assert [x["id"] for x in c.delete(f"/api/llm/{b['id']}", headers=ORIGIN).json()] == [a["id"]]
    assert c.post("/api/llm/99/activate", headers=ORIGIN).status_code == 409
    assert c.post("/api/settings", json={"llm_model": "x"}, headers=ORIGIN).status_code == 422

    seen = {}

    async def fake(client, model):
        seen.update(url=client.base_url, thinking=client.thinking, model=model)
        return {"ok": True, "detail": "ok", "model": model, "latency_ms": 5, "reply": "OK"}
    monkeypatch.setattr(api.diagnostics, "check_llm", fake)
    r = c.post(f"/api/llm/{a['id']}/test", headers=ORIGIN)
    assert r.json()["ok"] is True and "SECRET" not in r.text
    assert seen == {"url": a["base_url"], "thinking": "off", "model": "Qwen/R"}
    assert c.post(f"/api/llm/{a['id']}/test", headers=ORIGIN).status_code == 429


def test_connection_tests_are_rate_limited(rig, monkeypatch):
    async def fake(token, chat_id, http=None):
        return {"ok": True, "detail": "ok"}
    monkeypatch.setattr(api.diagnostics, "check_telegram", fake)
    rig.app.state.diag_last.clear()
    login(rig.client)
    assert rig.client.post("/api/test/telegram", headers=ORIGIN).status_code == 200
    assert rig.client.post("/api/test/telegram", headers=ORIGIN).status_code == 429


def test_status_endpoint_needs_login_and_has_no_secrets(rig):
    assert rig.client.get("/api/status").status_code == 401
    login(rig.client)
    r = rig.client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert {"feed", "ai_busy", "next_ai", "watch", "t1", "last", "llm_today"} <= set(body)
    assert body["next_ai"]["agent"] == "Entry Agent"
    assert not any(v in r.text for v in SECRETS.values())


def test_decisions_carry_guard_text(rig, sf):
    login(rig.client)
    with sf() as s:
        _decision(s, action="LONG", status="REJECTED", guard_reason="sl_too_far", ts=NOW + 2)
        _decision(s, status="NO_ACTION", ts=NOW + 1)
    d = rig.client.get("/api/decisions", params={"no_trade": "true"}).json()
    rej = next(x for x in d if x["status"] == "REJECTED")
    assert rej["guard_text"] == "jarak SL terlalu lebar (> 3x ATR 1h) (sl_too_far)"
    assert next(x for x in d if x["status"] == "NO_ACTION")["guard_text"] is None


def test_guard_text_uses_stored_detail(rig, sf, monkeypatch):
    import bot.web.api as api

    seen = []
    monkeypatch.setattr(api, "explain_guard_reason", lambda raw, detail=None: seen.append((raw, detail)) or "TXT")
    login(rig.client)
    detail = {"rr": 1.2, "min_rr": 1.5}
    with sf() as s:
        _decision(s, action="LONG", status="REJECTED", guard_reason="rr_too_low",
                  guard_detail=json.dumps(detail), ts=NOW + 2)
        _decision(s, action="LONG", status="REJECTED", guard_reason="trade_active", ts=NOW + 1)
    d = rig.client.get("/api/decisions", params={"status": "REJECTED"}).json()
    assert [(x["guard_reason"], x["guard_detail"], x["guard_text"]) for x in d] == [
        ("rr_too_low", detail, "TXT"), ("trade_active", None, "TXT")]
    assert ("rr_too_low", detail) in seen and ("trade_active", None) in seen
    seen.clear()
    act = rig.client.get("/api/activity").json()
    rej = next(a for a in act if a.get("guard_reason") == "rr_too_low")
    assert rej["guard_text"] == "TXT" and rej["guard_detail"] == detail
    assert ("rr_too_low", detail) in seen


def test_brake_reset_needs_login_and_origin(rig):
    assert rig.client.post("/api/brakes/reset?account=AI", headers=ORIGIN).status_code == 401
    login(rig.client)
    assert rig.client.post("/api/brakes/reset?account=AI", headers={"Origin": "http://evil.example"}).status_code == 403


def test_brake_reset_clears_counters_and_announces(rig, monkeypatch):
    login(rig.client)
    monkeypatch.setattr(api, "_now", lambda: NOW + 1000)
    a = rig.ai_broker.open(order(), "FIRST", 24, NOW + 100, price=100_000.0)
    rig.ai_broker.close(a.id, 99_700.0, NOW + 200)  # loss today
    before = rig.client.get("/api/state").json()["brakes"]["AI"]
    assert before["entries"] == 1 and before["losing_streak"] == 1
    r = rig.client.post("/api/brakes/reset?account=AI", headers=ORIGIN)
    assert r.status_code == 200
    ai = r.json()["AI"]
    assert set(r.json()) == {"AI", "AIP", "SPK"}
    assert ai["entries"] == 0 and ai["losing_streak"] == 0 and ai["realized_today_pct"] == 0
    after = rig.client.get("/api/state").json()["brakes"]
    assert after == r.json()
    assert len(rig.runner.notifier.sent) == 1 and rig.runner.notifier.sent[0].startswith("Daily Brake AI di-reset dari web\n")


def test_brake_reset_of_the_planner_only(rig, monkeypatch):
    login(rig.client)
    monkeypatch.setattr(api, "_now", lambda: NOW + 1000)
    a = rig.ai_broker.open(order(), "FIRST", 24, NOW + 100, price=100_000.0)
    rig.ai_broker.close(a.id, 99_700.0, NOW + 200)
    got = rig.client.post("/api/brakes/reset?account=AIP", headers=ORIGIN).json()
    assert got["AI"]["entries"] == 1 and got["AIP"]["entries"] == 0
    assert rig.runner.notifier.sent[0].startswith("Daily Brake AI Perencana di-reset dari web\n")
    for query in ("?account=T1", ""):
        assert rig.client.post(f"/api/brakes/reset{query}", headers=ORIGIN).status_code == 422


def test_static_files_are_revalidated(rig):
    """Sesudah deploy, browser tidak boleh mencampur file JS lama dan baru: selalu tanya server, 304 bila sama."""
    c = rig.client
    r = c.get("/static/shell.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    again = c.get("/static/shell.js", headers={"if-none-match": r.headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == "no-cache" and again.content == b""
    three = "/static/vendor/three.module.min.js"
    assert c.get(three).headers["cache-control"] == "no-cache"
    assert "immutable" in c.get(three + "?v=170").headers["cache-control"]  # 690 KB: cukup diunduh sekali
    assert c.get("/static/vendor/tidak-ada.js?v=1").headers.get("cache-control") != "public, max-age=31536000, immutable"
    assert c.get("/static/shell.js?v=1").headers["cache-control"] == "no-cache"


def test_security_headers_on_every_answer(rig):
    for path in ("/login", "/api/health", "/static/app.css", "/api/state"):
        h = rig.client.get(path).headers
        assert "frame-ancestors 'none'" in h["content-security-policy"] and "script-src 'self';" in h["content-security-policy"]
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert h["referrer-policy"] == "same-origin" and "strict-transport-security" not in h
    rig.env.cookie_secure = True
    assert rig.client.get("/login").headers["strict-transport-security"].startswith("max-age=")


def test_pages_have_no_inline_script():
    for page in STATIC.glob("*.html"):
        for tag in re.findall(r"<script[^>]*>", page.read_text()):
            assert "src=" in tag, page.name


def real_ai(rig, sf):
    rig.runner.ai = AIRunner(sf, rig.ai_broker, FakeAgent(), FakePM(), rig.runner.notifier, rig.hub, FakeMarket(), rig.env)


def test_close_ai_position_by_hand(rig, sf):
    real_ai(rig, sf)
    t = rig.ai_broker.open(order(), "FIRST", 24, NOW, price=100_000.0)
    assert rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN).status_code == 401
    login(rig.client)
    assert rig.client.post(f"/api/trades/{t.id}/close").status_code == 403  # tanpa Origin
    assert rig.client.post(f"/api/trades/{t.id}/cancel", headers=ORIGIN).status_code == 409  # sudah terisi
    rig.runner.synced = lambda: False
    assert rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN).status_code == 409  # harga tidak live
    rig.runner.synced = lambda: True
    rig.runner.price = 100_500.0
    r = rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN)
    assert r.status_code == 200
    with sf() as s:
        t = s.get(Trade, t.id)
        assert (t.status, t.exit_reason) == ("CLOSED", "MANUAL") and t.r_multiple > 0
        assert s.query(TradeEvent).filter_by(trade_id=t.id, kind="MANUAL").one().actor == "Pemilik"
    assert rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN).status_code == 409


def test_cancel_ai_limit_order_by_hand(rig, sf):
    real_ai(rig, sf)
    login(rig.client)
    t = rig.ai_broker.open(order(order_type="LIMIT", entry=99_000.0, sl=98_500.0, tp=100_000.0), "FIRST", 24, NOW)
    rig.runner.synced = lambda: True
    rig.runner.price = 100_500.0
    assert rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN).status_code == 409  # belum terisi
    assert rig.client.post(f"/api/trades/{t.id}/cancel", headers=ORIGIN).status_code == 200
    with sf() as s:
        assert s.get(Trade, t.id).status == "CANCELLED"
    assert rig.ai_broker.active_trade() is None


def test_baseline_trades_cannot_be_closed_by_hand(rig):
    login(rig.client)
    t = rig.t1_broker.open(order(), "T1", 24, NOW, price=100_000.0)
    rig.runner.synced = lambda: True
    rig.runner.price = 100_500.0
    assert rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN).status_code == 409
    assert rig.t1_broker.active_trade() is not None


def test_manual_close_needs_a_new_live_price(rig, sf, monkeypatch):
    real_ai(rig, sf)
    monkeypatch.setattr("bot.web.api.LIVE_PRICE_TIMEOUT_S", 0.05)
    login(rig.client)
    t = rig.ai_broker.open(order(), "FIRST", 24, NOW, price=100_000.0)
    rig.runner.price = 100_500.0
    rig.runner._price_at = int(time.time()) - 55  # masih dianggap sinkron, tetapi harganya sudah lama
    r = rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN)
    assert r.status_code == 409 and rig.ai_broker.active_trade() is not None


# ---- AI Perencana (akun AIP) ------------------------------------------------------------------
def add_planner(rig, sf, on=True):
    with sf() as s:
        save_settings(s, {"planner_enabled": on, "llm_model": "m"})
    broker = PaperBroker("AIP", sf, FEES)
    planner = PlannerRunner(sf, broker, FakeAgent(), FakePM(), rig.runner.notifier, rig.hub, PlanMarket(), rig.env)
    rig.runner.planner, rig.runner.planner_broker = planner, broker
    return planner, broker


def add_follow(rig, sf, on=True):
    with sf() as s:
        save_settings(s, {"spike_enabled": on})
    broker = PaperBroker("SPK", sf, FEES)
    rig.runner.follow = FollowRunner(sf, broker, rig.runner.notifier, rig.hub, PlanMarket(), rig.env)
    rig.runner.follow_broker = broker
    return broker


def scenario(**kw):
    return Scenario(**(LONG | {"ts": NOW, "renewed_ts": NOW} | kw))


def test_planner_state_positions_brakes_and_scenarios(rig, sf):
    planner, broker = add_planner(rig, sf)
    planner.scenarios = [scenario()]
    login(rig.client)
    t = broker.open(order(), "PLAN", 24, NOW + 60, price=100_000.0)
    broker.add(t.id, 100_600.0, 100_100.0, 2, 50_400.0, NOW + 120)
    rig.runner.price = 100_700.0
    st = rig.client.get("/api/state").json()
    pos = st["positions"]["AIP"]
    assert pos["base_price"] == t.fill_price and pos["added_ts"] == NOW + 120 and pos["unrealized_r"] > 0
    assert st["positions"]["AI"] is None
    assert st["planner"]["enabled"] is True and st["planner"]["switched_on"] is True
    (sc,) = st["planner"]["scenarios"]
    assert set(sc) == {"side", "zone_low", "zone_high", "confirm_price", "stop_loss", "take_profit",
                       "invalid_price", "state", "reason", "age_minutes", "expires_in_minutes"}
    with sf() as s:
        save_settings(s, {"bot_enabled": False})
    off = rig.client.get("/api/state").json()["planner"]
    assert off["enabled"] is False and off["switched_on"] is True
    status = rig.client.get("/api/status").json()
    assert set(status["planner"]) == {"enabled", "switched_on", "next_ts", "note", "ai_busy"}


def test_lonjakan_state_close_and_own_brake_reset(rig, sf, monkeypatch):
    broker = add_follow(rig, sf)
    login(rig.client)
    monkeypatch.setattr(api, "_now", lambda: NOW + 1000)
    lost = broker.open(order(), "SPIKE", 72, NOW + 10, price=100_000.0, trail=True)
    broker.close(lost.id, 99_000.0, NOW + 20)
    t = broker.open(order(), "VOLUME", 72, NOW + 30, price=100_000.0, trail=True)
    rig.runner.price = 100_500.0
    st = rig.client.get("/api/state").json()
    assert st["spike"]["enabled"] is True and st["spike"]["version"]["trades"] == 2
    assert st["positions"]["SPK"]["id"] == t.id and st["positions"]["SPK"]["tp"] is None
    assert st["brakes"]["SPK"]["entries"] == 2 and st["brakes"]["AIP"]["entries"] == 0
    r = rig.client.post("/api/brakes/reset?account=SPK", headers=ORIGIN)
    assert r.status_code == 200 and r.json()["SPK"]["losing_streak"] == 0
    assert rig.runner.notifier.sent[-1].startswith("Daily Brake Lonjakan di-reset dari web\n")
    assert rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN).status_code == 200
    with sf() as s:
        assert s.get(Trade, t.id).exit_reason == "MANUAL"
    trades = rig.client.get("/api/trades", params={"account": "SPK"}).json()
    assert {x["id"] for x in trades} == {lost.id, t.id}


def test_lonjakan_has_its_own_version_button(rig, sf, monkeypatch):
    add_planner(rig, sf)
    broker = add_follow(rig, sf)
    login(rig.client)
    monkeypatch.setattr(api, "_now", lambda: NOW + 1000)
    t = broker.open(order(), "SPIKE", 72, NOW, price=100_000.0, trail=True)
    broker.close(t.id, 99_000.0, NOW + 10)
    r = rig.client.post("/api/versions?account=SPK", headers=ORIGIN, json={"number": 1})
    assert r.status_code == 201 and r.json()["number"] == 2
    st = rig.client.get("/api/state").json()
    assert (st["spike"]["version"]["number"], st["planner"]["version"]["number"]) == (2, 1)
    assert rig.runner.notifier.sent[-1].startswith("Lonjakan versi 2 dimulai dari web\n")
    for bad in ("AI", "T1"):
        assert rig.client.post(f"/api/versions?account={bad}", headers=ORIGIN, json={"number": 1}).status_code == 422


def test_close_planner_position_by_hand(rig, sf):
    real_ai(rig, sf)
    planner, broker = add_planner(rig, sf)
    login(rig.client)
    t = broker.open(order(), "PLAN", 24, NOW, price=100_000.0)
    rig.runner.synced = lambda: True
    rig.runner.price = 100_500.0
    assert rig.client.post(f"/api/trades/{t.id}/cancel", headers=ORIGIN).status_code == 409
    assert rig.client.post(f"/api/trades/{t.id}/close", headers=ORIGIN).status_code == 200
    with sf() as s:
        assert (s.get(Trade, t.id).status, s.get(Trade, t.id).exit_reason) == ("CLOSED", "MANUAL")
    limit = broker.open(order(order_type="LIMIT", entry=99_000.0, sl=98_500.0, tp=100_000.0), "PLAN", 24, NOW)
    assert rig.client.post(f"/api/trades/{limit.id}/cancel", headers=ORIGIN).status_code == 200
    rig.runner.planner = None
    again = broker.open(order(), "PLAN", 24, NOW, price=100_000.0)
    assert rig.client.post(f"/api/trades/{again.id}/close", headers=ORIGIN).status_code == 409


def test_planner_account_in_lists(rig, sf):
    add_planner(rig, sf)
    login(rig.client)
    t = rig.runner.planner_broker.open(order(), "PLAN", 24, NOW, price=100_000.0)
    rig.ai_broker.open(order(), "FIRST", 24, NOW, price=100_000.0)
    got = rig.client.get("/api/trades", params={"account": "AIP"}).json()
    assert [x["id"] for x in got] == [t.id]
    assert rig.client.get("/api/equity").json()["AIP"] == []
    with sf() as s:
        _decision(s, ts=NOW + 1)
        _decision(s, ts=NOW + 2, account="AIP", role="PLAN", agent="AI Perencana", action="NONE")
    assert [d["account"] for d in rig.client.get("/api/decisions").json()] == ["AIP", "AI"]
    for account in ("AI", "AIP"):
        d = rig.client.get("/api/decisions", params={"account": account}).json()
        assert [x["account"] for x in d] == [account]
    assert rig.client.get("/api/decisions", params={"account": "T1"}).status_code == 422
    assert "stats" in rig.client.get("/api/performance").json()
    assert rig.client.get("/api/performance").json()["planner"]["decisions"][0]["verdict"] == "few"


def test_plan_decision_detail_has_its_scenarios(rig, sf):
    login(rig.client)
    with sf() as s:
        _decision(s, ts=NOW + 1, account="AIP", role="PLAN", agent="AI Perencana", action="REPLACE")
        _decision(s, ts=NOW + 2)
        plan_id, other = [d.id for d in s.query(AIDecision).order_by(AIDecision.ts)]
        base = {k: v for k, v in LONG.items()} | {"decision_id": plan_id, "ts": NOW, "renewed_ts": NOW}
        s.add(PlanScenario(**base, state="REJECTED", ended_ts=NOW, end_reason="net_rr_too_low"))
        s.add(PlanScenario(**base, state="ENTERED", touched_ts=NOW + 5, ended_ts=NOW + 9, trade_id=4))
        s.add(PlanScenario(**base, state="EXPIRED", ended_ts=NOW + 9, end_reason="waktunya habis"))
        s.commit()
    rows = rig.client.get(f"/api/decisions/{plan_id}").json()["scenarios"]
    assert [r["state"] for r in rows] == ["REJECTED", "ENTERED", "EXPIRED"]
    assert rows[0]["end_text"] == "rasio R:R setelah biaya di bawah batas minimum setting (net_rr_too_low)"
    assert (rows[1]["end_text"], rows[1]["trade_id"], rows[1]["touched_ts"]) == (None, 4, NOW + 5)
    assert rows[2]["end_text"] == "waktunya habis"
    for key in (*LONG, "ended_ts", "end_reason"):
        assert key in rows[0]
    assert "scenarios" not in rig.client.get(f"/api/decisions/{other}").json()


def test_plan_list_shows_what_became_of_the_plan(rig, sf):
    login(rig.client)
    cases = {
        "entered": [("REPLACED", NOW + 9, "rencana lain", None), ("ENTERED", NOW + 5, None, 4)],
        "waiting": [("INVALID", NOW + 9, "harga batal tersentuh", None), ("ARMED", None, None, None)],
        "ended": [("INVALID", NOW + 3, "harga batal tersentuh", None), ("DROPPED", NOW + 9, "bot dimulai ulang", None),
                  ("REJECTED", NOW + 20, "net_rr_too_low", None)],
        "rejected": [("REJECTED", NOW, "net_rr_too_low", None)],
    }
    with sf() as s:
        for i, rows in enumerate(cases.values()):
            _decision(s, ts=NOW + i, account="AIP", role="PLAN", agent="AI Perencana", action="REPLACE")
            did = s.query(AIDecision).order_by(AIDecision.id.desc()).first().id
            for state, ended, why, trade in rows:
                s.add(PlanScenario(**LONG, decision_id=did, ts=NOW, renewed_ts=NOW, state=state, ended_ts=ended,
                                   end_reason=why, trade_id=trade))
        _decision(s, ts=NOW + 50)
        s.commit()
    entry, *plans = rig.client.get("/api/decisions").json()
    assert "outcome" not in entry
    assert [d["outcome"] for d in reversed(plans)] == [
        {"state": "ENTERED", "end_text": None, "trade_id": 4}, {"state": "ARMED", "end_text": None, "trade_id": None},
        {"state": "DROPPED", "end_text": "bot dimulai ulang", "trade_id": None}, None]


def test_kept_plan_names_the_plan_it_goes_on_with(rig, sf):
    login(rig.client)
    plan = dict(account="AIP", role="PLAN", agent="AI Perencana")
    with sf() as s:
        _decision(s, ts=NOW, action="REPLACE", status="ACCEPTED", **plan)
        did = s.query(AIDecision).one().id
        s.add(PlanScenario(**LONG, decision_id=did, ts=NOW, renewed_ts=NOW + 3604, state="INVALID", ended_ts=NOW + 7000))
        _decision(s, ts=NOW + 3600, action="KEEP", status="NO_ACTION", **plan)
        _decision(s, ts=NOW + 7200, action="KEEP", status="NO_ACTION", **plan)  # skenarionya sudah berakhir
        s.commit()
    late, kept, _ = rig.client.get("/api/decisions").json()
    assert kept["outcome"] == {"state": "KEPT", "plan_at": fmt_wib(NOW)[11:16]} and late["outcome"] is None


def test_planner_switch_saved_through_settings(rig):
    login(rig.client)
    assert rig.client.get("/api/settings").json()["planner_enabled"] is False
    r = rig.client.post("/api/settings", json={"planner_enabled": True}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["planner_enabled"] is True
    assert rig.client.get("/api/settings").json()["planner_enabled"] is True


def test_pages_offer_the_planner_account(rig):
    login(rig.client)
    audit = rig.client.get("/audit").text
    assert '<option value="AIP">AI Perencana</option>' in audit and '<option value="PLAN">Skenario</option>' in audit
    assert "AI Perencana" in rig.client.get("/performance").text
    for page in ("/", "/process", "/performance"):
        assert 'data-account="SPK"' in rig.client.get(page).text, page
    assert '<option value="SPK">Lonjakan</option>' in audit
    settings = rig.client.get("/settings").text
    assert "semua akun" in settings and 'id="version-new-AIP"' in settings and 'id="version-new-SPK"' in settings


def test_activity_shows_scenario_events_but_not_kept_plans(rig, sf):
    login(rig.client)
    levels = dict(side="LONG", zone_low=99_400.0, zone_high=99_800.0, confirm_price=100_000.0, stop_loss=99_300.0,
                  take_profit=101_700.0, invalid_price=99_350.0, reason="pullback")
    with sf() as s:
        for ts, action, status in ((NOW, "REPLACE", "ACCEPTED"), (NOW + 10, "KEEP", "ACCEPTED"),
                                   (NOW + 20, "REPLACE", "REJECTED")):
            s.add(AIDecision(ts=ts, role="PLAN", agent="AI Perencana", trigger="HOUR_CLOSE", model="m", prompt="",
                             raw_response="", action=action, status=status, account="AIP"))
        s.commit()
        ids = [d.id for d in s.query(AIDecision).filter(AIDecision.role == "PLAN").order_by(AIDecision.ts)]

        def add(ts, state, reason, touched=None, did=ids[0]):
            s.add(PlanScenario(decision_id=did, ts=NOW, renewed_ts=NOW, state=state, touched_ts=touched, ended_ts=ts,
                               end_reason=reason, **levels))
        add(NOW + 5, "INVALID", "harga batal tertembus", touched=NOW + 3)
        add(NOW + 6, "REJECTED", "net_rr_too_low", touched=NOW + 4)
        add(NOW + 7, "DROPPED", "harga sempat putus")
        add(NOW + 7, "DROPPED", "harga sempat putus")
        add(NOW + 8, "REPLACED", "rencana baru")
        add(NOW + 20, "REJECTED", "zone_too_wide", did=ids[2])
        s.commit()
    rows = [a for a in rig.client.get("/api/activity").json() if a["account"] == "AIP"]
    assert [a["ts"] - NOW for a in rows] == [20, 7, 6, 5, 4, 3, 0]
    assert not any(a["text"].startswith("KEEP") for a in rows)
    assert (rows[2]["actor"], rows[2]["guard_reason"]) == ("Risk Guard", "net_rr_too_low") and rows[2]["guard_text"]
    assert "batal, harga menembus 99,350" in rows[3]["text"] and "masuk zona" in rows[4]["text"]


def test_trades_by_page(rig):
    login(rig.client)
    for i in range(45):
        b = rig.ai_broker if i % 2 else rig.t1_broker
        t = b.open(order(), "FIRST" if i % 2 else "T1", 24, NOW + i * 10, price=100_000.0)
        b.close(t.id, 100_500.0, NOW + i * 10 + 5)
    get = lambda **p: rig.client.get("/api/trades", params=p).json()  # noqa: E731
    pages = [get(page=n, limit=20) for n in (1, 2, 3)]
    assert [len(p["items"]) for p in pages] == [20, 20, 5] and {p["total"] for p in pages} == {45}
    ids = [t["id"] for p in pages for t in p["items"]]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 45
    assert get(page=4, limit=20) == {"items": [], "total": 45}
    assert get(page=1, limit=20, account="AI")["total"] == 22
    assert rig.client.get("/api/trades", params={"page": 0}).status_code == 422
    assert isinstance(get(limit=20), list)


def test_new_planner_version(rig, sf, monkeypatch):
    _, broker = add_planner(rig, sf)
    url = "/api/versions?account=AIP"
    assert rig.client.post(url, headers=ORIGIN, json={"number": 1}).status_code == 401
    login(rig.client)
    assert rig.client.post(url, headers={"Origin": "http://evil.example"}).status_code == 403
    assert rig.client.get("/api/state").json()["planner"]["version"] == {"number": 1, "started_ts": None, "trades": 0}
    assert rig.client.post(url, headers=ORIGIN, json={"number": 1}).status_code == 409  # belum ada trade
    t = broker.open(order(), "PLAN", 24, NOW, price=100_000.0)
    broker.close(t.id, 100_000.0, NOW + 10)
    with sf() as s:
        s.get(Trade, t.id).r_multiple = -10.5
        s.commit()
    held = broker.open(order(), "PLAN", 24, NOW + 20, price=100_000.0)
    monkeypatch.setattr(api, "_now", lambda: NOW + 1000)
    r = rig.client.post(url, headers=ORIGIN, json={"number": 1})
    assert r.status_code == 201 and r.json() == {"number": 2, "started_ts": NOW + 1000, "trades": 0}
    state = rig.client.get("/api/state").json()
    assert state["planner"]["version"] == r.json()
    assert state["spike"]["version"]["number"] == 1
    assert state["positions"]["AIP"]["id"] == held.id  # posisi terbuka tidak disentuh
    sent = rig.runner.notifier.sent
    assert len(sent) == 1 and sent[0].startswith("AI Perencana versi 2 dimulai dari web\n")
    assert "Versi 1: 1 trade, \u221210.50R" in sent[0] and "posisi yang masih terbuka" in sent[0].lower()
    assert rig.client.post(url, headers=ORIGIN, json={"number": 1}).status_code == 409
    broker.close(held.id, 100_000.0, NOW + 1010)
    broker.open(order(), "PLAN", 24, NOW + 1020, price=100_000.0)
    stale = rig.client.post(url, headers=ORIGIN, json={"number": 1})  # halaman lama di perangkat lain
    assert stale.status_code == 409 and "versi 2" in stale.json()["detail"]
    assert rig.client.post(url, headers=ORIGIN).status_code == 422 and len(sent) == 1
    assert rig.client.get("/api/state").json()["planner"]["version"]["number"] == 2


def test_performance_has_the_moves_of_lonjakan(rig, sf):  # noqa: F811
    login(rig.client)
    with sf() as s:
        s.add(ReportMove(account="SPK", ts=NOW, start_ts=NOW - 3600, side="SHORT", pct=-4.4, kind="SLOW", result="MISSED", reason="x"))
        s.commit()
    body = rig.client.get("/api/performance").json()
    assert body["planner"]["decisions"][0]["moves_total"] == 0
    got = body["spike"]["moves"][0]
    assert (got["version"], got["moves_total"], got["moves_caught"], got["moves"][0]["side"]) == (1, 1, 0, "SHORT")


def test_heavy_reads_do_not_hold_up_prices(rig, sf, monkeypatch):
    """Query yang besar berjalan di thread lain: harga diproses di event loop yang sama dengan halaman web."""
    import threading
    from bot.web import api
    login(rig.client)
    seen = []
    with sf() as s:
        _decision(s, parsed="{}")
    for name in ("performance_summary", "decision_dict", "trade_dict", "period_bounds", "_scenario_activity"):
        real = getattr(api, name)
        monkeypatch.setattr(api, name, lambda *a, real=real, name=name, **kw: (
            seen.append((name, threading.current_thread().name)), real(*a, **kw))[1])
    rig.ai_broker.open(order(), "FIRST", 24, NOW, price=100_000.0)
    for path in ("performance", "decisions", "trades", "equity", "activity"):
        assert rig.client.get(f"/api/{path}").status_code == 200
    assert {n for n, _ in seen} == {"performance_summary", "decision_dict", "trade_dict", "period_bounds", "_scenario_activity"}
    assert all("AnyIO worker" in thread for _, thread in seen), seen


def test_kept_plans_reads_only_the_plans_it_needs(rig, sf):
    from bot.web.api import _plans_behind, kept_plans
    with sf() as s:
        def plan(ts, action="REPLACE", status="ACCEPTED"):
            _decision(s, ts=ts, role="PLAN", agent="AI Perencana", account="AIP", action=action, status=status)
            d = s.query(AIDecision).order_by(AIDecision.id.desc()).first()
            if action == "REPLACE":
                s.add(PlanScenario(decision_id=d.id, ts=ts, renewed_ts=ts + 100, side="LONG", zone_low=1, zone_high=2,
                                   confirm_price=3, stop_loss=0.5, take_profit=9, invalid_price=0.4, reason="x", state="EXPIRED"))
                s.commit()
            return d
        for i in range(30):
            plan(NOW + i)
        last = plan(NOW + 60)
        first_keep = plan(NOW + 90, "KEEP")
        newer = plan(NOW + 120)
        late = plan(NOW + 300, "KEEP")  # skenarionya sudah berakhir
        assert [p[0] for p in _plans_behind(s, [late, first_keep])] == [last.id, newer.id]
        assert set(kept_plans(s, [late, first_keep])) == {first_keep.id}
        assert kept_plans(s, []) == {}


def test_web_reads_cannot_take_every_database_connection(rig):
    """15 koneksi dipakai bersama pemrosesan harga, jadi halaman web hanya boleh memakai sebagian."""
    from anyio import to_thread

    from bot.web.app import WEB_THREADS

    async def tokens():
        return to_thread.current_default_thread_limiter().total_tokens

    rig.runner.drain_timeout = 0.05
    with rig.client as c:
        assert c.portal.call(tokens) == WEB_THREADS <= 5
