"""Ringkasan volume, delta (CVD), dan DSS untuk AI Perencana."""
import asyncio

import httpx
import pytest

from bot import env_settings
from bot.market import flow as flow_mod
from bot.market.context import flow_summary
from bot.market.flow import BinanceFlow
from bot.market.indicators import dss
from bot.market.types import Candle

END = 1_797_008_400
Q = 900


def rows(end=END, n=96, buy=6.0, vol=10.0):
    out = []
    for i in range(n):
        t = end - (n - i) * Q
        out.append([t * 1000, "1", "1", "1", "1", str(vol), (t + Q) * 1000 - 1, "0", 5, str(buy), "0", "0"])
    return out


def client(body, seen=None, status=200):
    def handler(req):
        if seen is not None:
            seen.append(req)
        return httpx.Response(status, json=body)
    return BinanceFlow(httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_delta_is_taker_buy_minus_sell_over_volume():
    body, seen = rows(), []
    for r in body[-4:]:
        r[9] = "9"  # jam terakhir: 90% beli
    out = await client(body, seen).delta_pct(END + 8)
    assert out == {"1h": 80.0, "4h": 35.0, "24h": 22.5}
    [req] = seen
    assert req.url.host == "data-api.binance.vision" and req.method == "GET"
    assert dict(req.url.params) == {"symbol": "BTCUSDT", "interval": "15m", "startTime": str((END - 86400) * 1000),
                                    "endTime": str(END * 1000 - 1), "limit": "96"}


def hole():
    b = rows(n=97)
    del b[40]
    return b


@pytest.mark.parametrize("body", [
    [], {"code": -1}, rows(n=95), rows(end=END - Q), hole(), rows(vol=0.0, buy=0.0), [["x"]] * 96, rows(buy=float("nan"))
], ids=["empty", "error", "short", "stale", "hole", "zero", "broken", "nan"])
async def test_unusable_answer_is_none(body):
    import json

    def handler(req):
        return httpx.Response(200, content=json.dumps(body))
    f = BinanceFlow(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert await f.delta_pct(END + 8) is None


async def test_the_address_is_read_at_every_request():
    seen, at = [], ["https://a.test"]

    def handler(req):
        seen.append(str(req.url).split("?")[0])
        return httpx.Response(200, json=rows())
    f = BinanceFlow(httpx.AsyncClient(transport=httpx.MockTransport(handler)), lambda: at[0])
    await f.delta_pct(END)
    at[0] = "https://b.test/x"
    assert await f.delta_pct(END) is not None
    assert seen == ["https://a.test/api/v3/klines", "https://b.test/x/api/v3/klines"]


async def test_failure_and_slow_answer_are_none(monkeypatch):
    assert await client({}, status=451).delta_pct(END + 8) is None

    async def hang(req):
        await asyncio.sleep(30)
    monkeypatch.setattr(flow_mod, "TIMEOUT_S", 0.01)
    f = BinanceFlow(httpx.AsyncClient(transport=httpx.MockTransport(hang)))
    assert await asyncio.wait_for(f.delta_pct(END + 8), 1) is None


def sample(n=60):
    cs = [100 + ((i * 37) % 17) - 8 + i * 0.1 for i in range(n)]
    return [Candle(i * 3600, c, c + 1 + i % 3, c - 1 - i % 2, c, 1.0) for i, c in enumerate(cs)]


def test_dss_matches_the_measured_script():
    out = dss(sample(), 13, 8)
    assert [out[20], out[-2], out[-1]] == pytest.approx([11.88921615092067, 32.66579106862887, 29.211693545271917])
    assert dss([], 13, 8) == []
    flat = [Candle(i * 3600, 5, 5, 5, 5, 1) for i in range(50)]
    assert dss(flat, 13, 8)[-1] == 50


def c15(n=672, last=30.0):
    return [Candle(END - (n - i) * Q, 1, 1, 1, 1, last if i >= n - 4 else 10.0) for i in range(n)]


def test_flow_summary():
    d = {"1h": 1.0, "4h": 2.0, "24h": 3.0}
    out = flow_summary(c15(), sample(), sample(59), d)
    assert out["volume_vs_7d"] == {"1h": 2.96, "4h": 1.48} and out["delta_pct"] == d
    assert out["dss"]["1h"] == {"value": 29, "direction": "down"} and set(out["dss"]["4h"]) == {"value", "direction"}


def test_flow_summary_without_data_is_null():
    short = c15()[1:]
    assert flow_summary(short, sample(20), [], None) == {
        "volume_vs_7d": {"1h": None, "4h": None}, "delta_pct": None, "dss": {"1h": None, "4h": None}}


@pytest.mark.parametrize("bad", ["https://api.binance.com\u200b", "https://api.binance.com\u00ad"])
async def test_an_unusable_address_is_none_and_setting_refuses_invisible_characters(bad):
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=rows())))
    assert await BinanceFlow(http, lambda: bad).delta_pct(END) is None
    with pytest.raises(ValueError, match="binance_base_url"):
        env_settings.validate({"binance_base_url": bad})
