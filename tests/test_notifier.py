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
                qty=0.01, qty_open=0.01, leverage=2, risk_usdt=10.0,
                fees_usdt=0.40, funding_usdt=0.10, filled_ts=1_700_000_000, closed_ts=1_700_008_100,
                r_multiple=1.987, ai_reason="breakout valid", realized_pnl_usdt=19.87)
    base.update(kw)
    return SimpleNamespace(**base)


def test_fmt_closed_contains_r_and_reason():
    text = fmt_closed(trade(), balance=1019.87)
    assert text.startswith("[PAPER] ")
    assert "#7 LONG ditutup (TP)" in text and "+1.99R" in text and "1,019.87 USDT" in text
    assert "+19.87 USDT" in text and "0.50 USDT" in text and "2j 15m" in text
    assert "T1 Baseline" in fmt_closed(trade(account="T1"))
    assert "-0.50R" in fmt_closed(trade(r_multiple=-0.5, exit_reason="SL"))


def test_fmt_rejected_names_risk_guard_and_agent():
    d = EntryDecision(action="LONG", entry=100000, stop_loss=99500, take_profit=101000, reason="x")
    text = fmt_rejected("Entry Agent", d, "rr_too_low")
    assert text.startswith("[PAPER] Risk Guard menolak Entry Agent")
    assert "LONG @ 100,000.0" in text and "(rr_too_low)" in text
    pm = ManageDecision(action="TIGHTEN_SL", new_stop_loss=99800, reason="x")
    pm_txt = fmt_rejected("Position Manager", pm, "bep_zone", trade_id=7)
    assert "(#7)" in pm_txt and "PERKETAT SL → 99,800.0" in pm_txt and "(bep_zone)" in pm_txt


def test_other_formats_prefixed_and_named():
    o = fmt_order(trade())
    assert "Entry Agent" in o and "#7 order LONG (FIRST · LIMIT)" in o and "Margin: 500.00 USDT" in o and "2.00R" in o
    f = fmt_filled(trade(account="T1"))
    assert "T1 Baseline" in f and "Margin: 500.05 USDT" in f and "Risk: 10.00 USDT" in f
    assert "kedaluwarsa" in fmt_expired(trade())
    d = ManageDecision(action="TIGHTEN_SL", new_stop_loss=100500, reason="kunci profit")
    m = fmt_manage(trade(), d, "diterima")
    assert m.startswith("[PAPER] Position Manager:") and "PERKETAT SL → 100,500.0" in m and "kunci profit" in m
    assert "Position Manager" in fmt_tp_released(trade()) and "TP awal 102,000.0" in fmt_tp_released(trade())
    assert fmt_brakes("max_entries").startswith("[PAPER] Daily Brake") and "(max_entries)" in fmt_brakes("max_entries")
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


def test_fmt_rejected_and_brakes_with_detail():
    d = EntryDecision(action="LONG", entry=100, stop_loss=90, take_profit=112, reason="x")
    detail = dict(rr=1.2, min_rr=1.5, order_type="MARKET", entry=100, risk=10, reward=12, atr1h=20,
                  tp_needed=115, side="LONG")
    text = fmt_rejected("Entry Agent", d, "rr_too_low", detail=detail)
    assert text.split("\n")[2:] == [
        "Alasan tolak: R:R 1.20 di bawah minimum 1.50 (rr_too_low)",
        "Hitungan: risiko 10 (0.50× ATR 1h), target 12, di harga live 100 (MARKET)",
        "Supaya lolos: TP minimal 115"]
    assert fmt_brakes("daily_loss", dict(pnl_pct=-5.2, max_pct=-5)) == \
        "[PAPER] Daily Brake: aktif — PnL hari ini −5.20% (batas −5%) (daily_loss)"
    assert fmt_brakes("daily_loss") == fmt_brakes("daily_loss", None)
