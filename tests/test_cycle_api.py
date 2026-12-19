import asyncio
import time

import pytest

from bot.cycle.service import CycleService
from bot.cycle.source import START_TS, BinanceError
from bot.cycle.store import upsert
from bot.market.types import Candle
from bot.web.app import create_app
from tests.test_web import ORIGIN, PW, Rig, sf  # noqa: F401  (sf fixture)

D = 86400


def _daily(n, start=START_TS):
    return [Candle(start + i * D, 100.0, 101.0, 99.0, 100.0, 1.0) for i in range(n)]


class FakeClient:
    def __init__(self, fail=False, delay=0.0):
        self.fail, self.delay = fail, delay

    async def fetch(self, interval, start, limit=1000):
        await asyncio.sleep(self.delay)
        if self.fail:
            raise BinanceError("down")
        return []


def _client(sf, cycle):
    rig = Rig(sf)
    rig.app = create_app(sf, None, rig.hub, rig.feed, rig.env, cycle=cycle)
    from fastapi.testclient import TestClient
    c = TestClient(rig.app, base_url="http://testserver", follow_redirects=False)
    return c


def _login(c):
    r = c.post("/api/login", json={"username": "owner", "password": PW}, headers=ORIGIN)
    assert r.status_code == 200


def test_cycle_candles_requires_login(sf):
    c = _client(sf, CycleService(sf, FakeClient()))
    assert c.get("/api/cycle/candles?tf=1d").status_code == 401


def test_cycle_candles_paged(sf):
    with sf() as s:
        upsert(s, "1d", _daily(10))
    c = _client(sf, CycleService(sf, FakeClient()))
    _login(c)
    out = c.get(f"/api/cycle/candles?tf=1d&before={START_TS + 8 * D}&limit=3").json()
    assert [x["time"] for x in out] == [START_TS + i * D for i in (5, 6, 7)]
    assert c.get("/api/cycle/candles?tf=2d").status_code == 422


def test_cycle_state_not_ready_when_empty(sf):
    c = _client(sf, CycleService(sf, FakeClient()))
    _login(c)
    r = c.get("/api/cycle/state")
    assert r.status_code == 200
    assert r.json()["ready"] is False
    assert "data" in r.json()


def test_sync_error_kept_and_old_data_served(sf):
    with sf() as s:
        upsert(s, "1d", _daily(5))
    svc = CycleService(sf, FakeClient(fail=True))
    asyncio.run(svc.sync_once(START_TS + 400 * D))
    st = svc.state(START_TS + 400 * D)
    assert st["data"]["error"] and "1d" in st["data"]["error"]
    assert st["data"]["last"]["1d"] == START_TS + 4 * D
    c = _client(sf, svc)
    _login(c)
    assert len(c.get("/api/cycle/candles?tf=1d").json()) == 5


def test_state_recomputed_after_new_daily(sf):
    svc = CycleService(sf, FakeClient())
    now = START_TS + 400 * D
    assert svc.state(now)["ready"] is False
    with sf() as s:
        upsert(s, "1d", _daily(200))
    asyncio.run(svc.sync_once(now))
    assert svc.state(now)["ready"] is True


def test_cycle_page_route(sf):
    c = _client(sf, CycleService(sf, FakeClient()))
    assert c.get("/cycle").status_code in (302, 303, 307, 401)
    _login(c)
    assert c.get("/cycle").status_code == 200


def test_cycle_503_without_service(sf):
    c = _client(sf, None)
    _login(c)
    assert c.get("/api/cycle/state").status_code == 503


def test_service_start_does_not_block(sf):
    svc = CycleService(sf, FakeClient(delay=1.0))

    async def go():
        t = time.monotonic()
        await svc.start()
        took = time.monotonic() - t
        await svc.stop()
        return took

    assert asyncio.run(go()) < 0.1
