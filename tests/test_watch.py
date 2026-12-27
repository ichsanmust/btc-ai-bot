import httpx

from bot import env_settings
from bot.models import Setting
from bot.notifier import Notifier
from bot.watch import FAILS_BEFORE_ALERT, Watch, credentials, probe


class Rec:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    async def send(self, text):
        self.sent.append(text)
        return self.ok


async def feed(w, *problems):
    for i, p in enumerate(problems):
        await w.step(p, 1_797_000_000 + i * 60)


async def test_alerts_once_after_repeated_failures_and_again_when_back():
    n = Rec()
    w = Watch(n)
    await feed(w, *["tidak menjawab"] * (FAILS_BEFORE_ALERT - 1))
    assert n.sent == []
    await feed(w, "tidak menjawab", "tidak menjawab")
    assert len(n.sent) == 1 and "tidak menjawab" in n.sent[0] and "SL dan TP" in n.sent[0]
    await feed(w, None, None)
    assert len(n.sent) == 2 and "normal lagi" in n.sent[1]


async def test_a_short_restart_is_not_reported():
    n = Rec()
    await feed(Watch(n), "x", None, "x", "x", None)
    assert n.sent == []


async def test_alert_is_repeated_until_telegram_accepts_it():
    n = Rec(ok=False)
    w = Watch(n)
    await feed(w, *["x"] * (FAILS_BEFORE_ALERT + 1))
    assert len(n.sent) == 2
    n.ok = True
    await feed(w, "x", "x")
    assert len(n.sent) == 3


async def test_probe_reads_health():
    async def ask(handler):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await probe(http, "http://bot/api/health")

    ok = {"status": "ok", "db": True, "feed_connected": True, "last_tick_age_s": 1, "loops_ok": True}
    assert await ask(lambda r: httpx.Response(200, json=ok)) is None
    assert "database" in await ask(lambda r: httpx.Response(503, json={**ok, "status": "degraded", "db": False}))
    assert "harga" in await ask(lambda r: httpx.Response(200, json={**ok, "status": "degraded", "last_tick_age_s": 400}))
    assert "tugas" in await ask(lambda r: httpx.Response(200, json={**ok, "status": "degraded", "loops_ok": False}))
    assert await ask(lambda r: httpx.Response(502, text="bad")) == "tidak menjawab dengan benar (HTTP 502)"

    def down(r):
        raise httpx.ConnectError("refused")
    assert await ask(down) == "tidak menjawab"


def test_credentials_keep_the_last_known_when_the_database_is_down(session_factory):
    class Env:
        telegram_bot_token, telegram_chat_id = "", ""
    with session_factory() as s:
        env_settings.save(s, {"telegram_bot_token": "123:abcdefghijk", "telegram_chat_id": "42"})
        before = s.query(Setting).count()
    known = credentials(session_factory, Env, ("", ""))
    assert known == ("123:abcdefghijk", "42")

    def broken():
        raise RuntimeError("db down")
    assert credentials(broken, Env, known) == known
    with session_factory() as s:
        assert s.query(Setting).count() == before


async def test_send_tells_whether_telegram_accepted_it():
    async def result(status):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status))) as http:
            return await Notifier("1:a", "2", http).send("x")
    assert await result(200) is True and await result(500) is False
    assert await Notifier("", "").send("x") is False
