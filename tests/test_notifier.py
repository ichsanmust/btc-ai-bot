import asyncio
import json
import logging
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx

from bot.ai.schemas import EntryDecision, ManageDecision
from bot.engine.ai_runner import CLOSE_KINDS
from bot.notifier import (Notifier, QueuedNotifier, payload, fmt_brakes, fmt_closed, fmt_error, fmt_expired, fmt_filled,
                          fmt_hold, fmt_manage, fmt_order, fmt_rejected, fmt_tp_released)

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


def test_fmt_closed():
    assert fmt_closed(trade(), balance=1019.87) == (
        "AI LONG #7: kena TP, +1.99R (+19.87 USDT)\n"
        "Entry: 100,010\n"
        "Keluar: 102,000 (setelah 2j 15m)\n"
        "Fee dan funding: 0.50 USDT\n"
        "Saldo: 1,019.87 USDT")
    assert fmt_closed(trade(account="T1", r_multiple=-0.5, exit_reason="SL")).startswith("T1 LONG #7: kena SL, -0.50R")
    assert fmt_closed(trade(account="T1L", exit_reason="LAIN")).startswith("T1-LONG #7: ditutup (LAIN), ")


def test_every_close_kind_has_a_label():
    for kind in CLOSE_KINDS:
        assert kind not in fmt_closed(trade(exit_reason=kind)).split("\n")[0].replace("kena SL", "").replace("kena TP", "")


def test_fmt_order_and_filled():
    assert fmt_order(trade()) == (
        "AI LONG #7: order limit 100,000\n"
        "SL: 99,000\n"
        "TP: 102,000 (2.00R)\n"
        "Risiko: 10.00 USDT\n"
        "Ukuran: 0.0100 BTC\n"
        "Margin: 500.00 USDT (2x)\n"
        "Alasan: breakout valid")
    assert fmt_order(trade(category="REENTRY")).startswith("AI LONG #7: order limit 100,000 (entry ulang)\n")
    assert fmt_filled(trade(account="T1L", order_type="MARKET", fill_price=100010.55)) == (
        "T1-LONG #7: terisi market di 100,010.6\n"
        "SL: 99,000\n"
        "TP: 102,000 (1.97R)\n"
        "Risiko: 10.00 USDT\n"
        "Ukuran: 0.0100 BTC\n"
        "Margin: 500.05 USDT (2x)")
    f = fmt_filled(trade(category="FLIP", side="SHORT", tp=None))
    assert f.startswith("AI SHORT #7: terisi limit di 100,010 (balik arah)\n") and "TP: trailing" in f
    assert fmt_expired(trade()) == "AI LONG #7: order limit 100,000 kedaluwarsa"


def test_fmt_manage():
    def m(action, **kw):
        return fmt_manage(trade(), ManageDecision(action=action, reason="kunci profit", **kw))

    assert m("TIGHTEN_SL", new_stop_loss=100500) == \
        "AI LONG #7: SL diperketat ke 100,500\nPosition Manager: kunci profit"
    assert m("CLOSE_NOW").startswith("AI LONG #7: ditutup Position Manager\n")
    assert m("PARTIAL_CLOSE").startswith("AI LONG #7: tutup 50%\n")
    assert m("RELEASE_TP").startswith("AI LONG #7: TP dilepas\n")
    assert fmt_tp_released(trade()) == "AI LONG #7: trailing aktif, SL 99,000\nTP awal: 102,000 (dilepas)"
    assert fmt_hold(trade(), ManageDecision(action="HOLD"), "HOUR_CLOSE") == "AI LONG #7: tahan (HOUR_CLOSE)"


def test_fmt_rejected_without_detail():
    d = EntryDecision(action="LONG", entry=100000, stop_loss=99500, take_profit=101000, reason="x")
    assert fmt_rejected(d, "rr_too_low") == (
        "AI LONG: entry 100,000 ditolak Risk Guard\n"
        "Rasio R:R di bawah batas minimum setting\n"
        "SL: 99,500\n"
        "TP: 101,000")
    assert fmt_rejected(d, "reverse: daily_loss").startswith(
        "AI LONG: balik arah 100,000 ditolak Risk Guard\nBatas rugi harian sudah tercapai\n")
    pm = ManageDecision(action="TIGHTEN_SL", new_stop_loss=99800, reason="x")
    text = fmt_rejected(pm, "bep_zone", trade_id=7, side="SHORT")
    assert text.startswith("AI SHORT #7: perketat SL ke 99,800 ditolak Risk Guard\nArea BEP")


def test_fmt_error():
    assert fmt_error("feed putus") == "Error: feed putus"


def test_payload_puts_app_name_on_top_and_bolds_the_head():
    p = payload("AI 📈 <b>*x*\nbaris & dua\nbaris tiga")
    assert p["text"] == "BTC AI Bot\nAI 📈 <b>*x*\n\nbaris & dua\nbaris tiga"
    assert json.loads(p["entities"]) == [{"type": "bold", "offset": 0, "length": 23}]  # emoji = 2 unit UTF-16
    assert payload("Data harga pulih")["text"] == "BTC AI Bot\nData harga pulih"


def test_payload_cuts_text_over_telegram_limit():
    room = 4096 - len("BTC AI Bot\n")
    assert payload("a" * room)["text"] == "BTC AI Bot\n" + "a" * room
    for text in ("a" * 5000, "📈" * 5000, "AI\n" + "a" * 5000, "AI\n" + "📈" * 5000):
        p = payload(text)
        size = len(p["text"].encode("utf-16-le")) // 2
        assert p["text"].endswith("...") and 4090 < size <= 4096
        assert json.loads(p["entities"])[0]["length"] <= size


async def test_send_posts_plain_text_to_telegram():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"] = str(req.url), req.content.decode()
        return httpx.Response(200, json={"ok": True})

    n = Notifier(TOKEN, "42", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    await n.send("halo")
    assert seen["url"] == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert "chat_id=42" in seen["body"] and "text=BTC+AI+Bot%0Ahalo" in seen["body"] and "entities=" in seen["body"]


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
    assert fmt_rejected(d, "rr_too_low", detail=detail).split("\n")[1:] == [
        "R:R 1.20 di bawah minimum 1.50",
        "Hitungan: risiko 10 (0.50× ATR 1h), target 12, di harga live 100 (MARKET)",
        "Supaya lolos: TP minimal 115",
        "SL: 90", "TP: 112"]
    assert fmt_brakes("daily_loss", dict(pnl_pct=-5.2, max_pct=-5)) == \
        "AI: entry ditahan Daily Brake\nPnL hari ini −5.20%, batas −5%"
    assert fmt_brakes("daily_loss") == fmt_brakes("daily_loss", None)


# ---- antrean kirim -------------------------------------------------------------------------------
async def test_queued_send_returns_before_telegram_answers():
    gate, got = asyncio.Event(), []

    async def slow(request):
        await gate.wait()
        got.append(parse_qs(request.content.decode())["text"][0])
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as http:
        n = QueuedNotifier("t", "1", http=http)
        await asyncio.wait_for(n.send("satu"), 0.2)
        await asyncio.wait_for(n.send("dua"), 0.2)
        assert got == []
        gate.set()
        await n.close()
    assert [t.split("\n")[1] for t in got] == ["satu", "dua"]


async def test_queue_close_gives_up_when_telegram_hangs():
    async def hang(request):
        await asyncio.Event().wait()

    async with httpx.AsyncClient(transport=httpx.MockTransport(hang)) as http:
        n = QueuedNotifier("t", "1", http=http, close_timeout=0.05)
        await n.send("x")
        await asyncio.wait_for(n.close(), 1)


async def test_queue_drops_oldest_when_full():
    gate, got = asyncio.Event(), []

    async def slow(request):
        await gate.wait()
        got.append(parse_qs(request.content.decode())["text"][0].split("\n")[1])
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as http:
        n = QueuedNotifier("t", "1", http=http, maxsize=2)
        for t in ("a", "b", "c"):
            await n.send(t)
        gate.set()
        await n.close()
    assert got == ["b", "c"]
