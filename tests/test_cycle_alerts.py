import pytest
from sqlalchemy.pool import StaticPool

from bot.cycle.alerts import alert_events
from bot.cycle.service import CycleService
from bot.db import init_db, make_engine, make_session_factory
from bot.settings_store import get_state, save_settings
from tests.conftest import NOW

D = 86400
T = 1_780_000_000


@pytest.fixture
def sf():
    engine = make_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    init_db(engine, NOW)
    return make_session_factory(engine)


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)


def _long(entry_ts=T, open_=False):
    return {"side": "long", "dcl_ts": entry_ts - 3 * D, "entry_ts": entry_ts, "entry": 50000.0, "sl": 46000.0,
            "exit_ts": None if open_ else entry_ts + 37 * D, "exit": None if open_ else 58000.0,
            "best": 60000.0, "r": 0.5 if open_ else 2.0, "reason": "berjalan" if open_ else "hari ke-40", "open": open_}


def _texts(events):
    return {k: text for k, text, _ in events}


def _state(signals=(), zones=()):
    return {"ready": True, "signals": list(signals), "zones": list(zones)}


def _service(sf, state):
    svc = CycleService(sf, client=None, notifier=FakeNotifier())
    svc.state = lambda now: state
    return svc


def test_alert_texts():
    ev = _texts(alert_events(_state([_long(open_=True)])))
    text = ev[f"long:{T}"]
    assert "LONG" in text and "50,000" in text and "46,000" in text and "8.0%" in text
    assert "bukan saran investasi" in text


def test_alert_exit_only_when_closed():
    assert not any(k.startswith("exit:") for k, _, _ in alert_events(_state([_long(open_=True)])))
    ev = _texts(alert_events(_state([_long()])))
    assert f"exit:long:{T}" in ev and "+2.00R" in ev[f"exit:long:{T}"]


def test_zone_alert():
    ev = _texts(alert_events(_state(zones=[{"kind": "hari ke-40", "start": T, "end": None}])))
    assert any(k == f"zone:hari ke-40:{T}" for k in ev) and "zona waspada" in ev[f"zone:hari ke-40:{T}"]


async def test_alerts_first_run_marks_without_sending(sf):
    svc = _service(sf, _state([_long()]))
    with sf() as s:
        save_settings(s, {"cycle_alert_telegram": True})
    assert await svc.check_alerts(T) == 0
    assert svc.notifier.sent == []
    with sf() as s:
        assert set(get_state(s, "cycle_alerts_sent")) == {f"long:{T}", f"exit:long:{T}"}


async def test_alerts_off_marks_without_sending(sf):
    svc = _service(sf, _state([_long()]))
    await svc.check_alerts(T)                       # first run: baseline
    svc.state = lambda now: _state([_long(), _long(T + 50 * D, open_=True)])
    assert await svc.check_alerts(T) == 0           # switch is off (default)
    assert svc.notifier.sent == []
    with sf() as s:
        assert f"long:{T + 50 * D}" in get_state(s, "cycle_alerts_sent")


async def test_alerts_send_new_once(sf):
    svc = _service(sf, _state([_long()]))
    await svc.check_alerts(T)
    with sf() as s:
        save_settings(s, {"cycle_alert_telegram": True})
    svc.state = lambda now: _state([_long(), _long(T + 50 * D, open_=True)])
    assert await svc.check_alerts(T) == 1
    assert len(svc.notifier.sent) == 1 and "LONG" in svc.notifier.sent[0]
    assert await svc.check_alerts(T) == 0


async def test_alerts_skip_when_not_ready_or_no_notifier(sf):
    svc = _service(sf, {"ready": False, "signals": [], "zones": []})
    assert await svc.check_alerts(T) == 0
    bare = CycleService(sf, client=None)
    bare.state = lambda now: _state([_long()])
    assert await bare.check_alerts(T) == 0


async def test_many_events_never_resent(sf):
    many = [_long(T + k * 60 * D) for k in range(400)]   # 800 events, more than any storage cap
    svc = _service(sf, _state(many))
    await svc.check_alerts(T)
    with sf() as s:
        save_settings(s, {"cycle_alert_telegram": True})
    assert await svc.check_alerts(T) == 0


async def test_failed_check_retries_same_day(sf):
    svc = _service(sf, _state([_long()]))
    svc._last_daily = lambda: T
    calls = []

    async def boom(now):
        calls.append(now)
        if len(calls) == 1:
            raise RuntimeError("db locked")
        return 0
    svc.check_alerts = boom
    with pytest.raises(RuntimeError):
        await svc._maybe_alert(T)
    await svc._maybe_alert(T)                       # same daily candle: must try again
    assert len(calls) == 2


def test_event_time_is_when_it_happened():
    ev = {k: ts for k, _, ts in alert_events(_state([_long()], [{"kind": "hari ke-40", "start": T, "end": None}]))}
    assert ev[f"long:{T}"] == T and ev[f"exit:long:{T}"] == T + 37 * D and ev[f"zone:hari ke-40:{T}"] == T


async def test_old_new_events_marked_not_sent(sf):
    svc = _service(sf, _state([_long()]))
    await svc.check_alerts(T)                                  # baseline
    with sf() as s:
        save_settings(s, {"cycle_alert_telegram": True})
    now = T + 200 * D
    old = dict(_long(T - 300 * D), side="short")              # appears only after a rule change
    svc.state = lambda now: _state([_long(), old, _long(now - D, open_=True)])
    assert await svc.check_alerts(now) == 1                   # only the recent long is sent
    with sf() as s:
        sent = get_state(s, "cycle_alerts_sent")
    assert f"short:{T - 300 * D}" in sent and f"exit:short:{T - 300 * D}" in sent


def test_alert_max_leverage_and_size():
    from bot.cycle.alerts import max_leverage
    assert max_leverage(50000, 46000) == 10          # stop 8%: 1/(0.08+0.005) = 11.7, capped at 10
    assert max_leverage(47625, 40833) == 6           # stop 14.3%: 1/0.148 = 6.7
    assert max_leverage(100, 104) == 10 and max_leverage(100, 130) == 3   # short side too: 1/0.305
    wide = dict(_long(), sl=40833.0, entry=47625.0)
    text = _texts(alert_events(_state([wide])))[f"long:{T}"]
    assert "Leverage maks 6x" in text and "rugi 1% saldo = posisi 7% saldo" in text
