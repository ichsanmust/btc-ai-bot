import logging
from types import SimpleNamespace

import httpx

from bot.ai.schemas import EntryDecision, ManageDecision
from bot.notifier import (Notifier, fmt_brakes, fmt_closed, fmt_error, fmt_expired, fmt_filled,
                          fmt_manage, fmt_order, fmt_rejected, fmt_tp_released)

TOKEN = "123456:SECRET-TOKEN"


def trade(**kw):
    base = dict(id=7, account="AI", category="FIRST", side="LONG", order_type="LIMIT",
                entry_price=100000.0, fill_price=100010.0, sl_current=99000.0, tp=102000.0,
                sl_initial=99000.0, tp_initial=102000.0, exit_price=102000.0, exit_reason="TP",
                r_multiple=1.987, ai_reason="breakout valid", realized_pnl_usdt=19.87)
    base.update(kw)
    return SimpleNamespace(**base)


def test_fmt_closed_contains_r_and_reason():
    text = fmt_closed(trade(), balance=1019.87)
    assert text.startswith("[PAPER] ")
    assert "TP" in text and "+1.99R" in text and "1019.87" in text
    assert "T1 Baseline" in fmt_closed(trade(account="T1"))
    assert "-0.50R" in fmt_closed(trade(r_multiple=-0.5, exit_reason="SL"))


def test_fmt_rejected_names_risk_guard_and_agent():
    d = EntryDecision(action="LONG", entry=1, stop_loss=1, take_profit=2, reason="x")
    text = fmt_rejected("Entry Agent", d, "R:R 1.2 < 1.5")
    assert text == "[PAPER] Risk Guard menolak Entry Agent: R:R 1.2 < 1.5"


def test_other_formats_prefixed_and_named():
    assert "Entry Agent" in fmt_order(trade()) and "LONG" in fmt_order(trade())
    assert "T1 Baseline" in fmt_filled(trade(account="T1"))
    assert "kedaluwarsa" in fmt_expired(trade())
    d = ManageDecision(action="CLOSE_NOW", reason="momentum habis")
    m = fmt_manage(trade(), d, "ditutup")
    assert m.startswith("[PAPER] Position Manager:") and "momentum habis" in m
    assert "Position Manager" in fmt_tp_released(trade())
    assert fmt_brakes("maks entry").startswith("[PAPER] Daily Brake")
    assert fmt_error("feed putus") == "[PAPER] Error: feed putus"


async def test_send_posts_plain_text_to_telegram():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"] = str(req.url), req.content.decode()
        return httpx.Response(200, json={"ok": True})

    n = Notifier(TOKEN, "42", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    await n.send("halo")
    assert seen["url"] == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert "chat_id=42" in seen["body"] and "text=halo" in seen["body"]


async def test_send_noop_without_token():
    def handler(req):
        raise AssertionError("must not call network")

    n = Notifier("", "42", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    await n.send("x")
    await Notifier(TOKEN, "", http=httpx.AsyncClient(transport=httpx.MockTransport(handler))).send("x")


async def test_send_swallows_http_error(caplog):
    def handler(req):
        raise httpx.ConnectError(f"boom {req.url}")

    n = Notifier(TOKEN, "42", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with caplog.at_level(logging.DEBUG):
        await n.send("x")
    assert caplog.records
    assert TOKEN not in caplog.text and "SECRET" not in caplog.text


async def test_send_non_2xx_logged_without_token(caplog):
    n = Notifier(TOKEN, "42", http=httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(401, text="Unauthorized"))))
    with caplog.at_level(logging.DEBUG):
        await n.send("x")
    assert "401" in caplog.text and TOKEN not in caplog.text
