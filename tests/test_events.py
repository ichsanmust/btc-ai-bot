from bot.events import EventHub, activity


async def test_hub_fanout_and_drop_oldest():
    hub = EventHub(maxsize=2)
    a, b = hub.subscribe(), hub.subscribe()
    for i in range(3):
        hub.publish("tick", {"i": i})
    assert [a.get_nowait()["data"]["i"] for _ in range(2)] == [1, 2]
    assert b.qsize() == 2
    hub.unsubscribe(a)
    hub.publish("status", {"ok": True})
    assert a.empty()
    assert b.get_nowait()["data"]["i"] == 2
    assert b.get_nowait() == {"type": "status", "data": {"ok": True}}


def test_activity_shape():
    assert activity("Entry Agent", "x", 5) == {
        "actor": "Entry Agent", "text": "x", "ts": 5, "level": "info", "trade_id": None}


def test_activity_carries_guard_detail(monkeypatch):
    import bot.events as events

    monkeypatch.setattr(events, "explain_guard_reason", lambda raw, detail=None: f"{raw}|{detail}")
    a = activity("Risk Guard", "x", 5, guard_reason="rr_too_low", guard_detail={"rr": 1.2})
    assert a["guard_reason"] == "rr_too_low" and a["guard_detail"] == {"rr": 1.2}
    assert a["guard_text"] == "rr_too_low|{'rr': 1.2}"
    b = activity("Risk Guard", "x", 5, guard_reason="trade_active")
    assert b["guard_text"] == "trade_active|None" and "guard_detail" not in b


def test_full_queue_drops_prices_before_anything_else():
    hub = EventHub(maxsize=4)
    q = hub.subscribe()
    hub.publish("position", {"n": 1})
    for i in range(3):
        hub.publish("tick", {"n": i})
    hub.publish("activity", {"n": 2})
    hub.publish("kline", {"n": 3})
    assert [m["type"] for m in (q.get_nowait() for _ in range(q.qsize()))] == [
        "position", "tick", "activity", "kline"]


def test_full_queue_without_prices_asks_the_browser_to_reload():
    hub = EventHub(maxsize=3)
    q = hub.subscribe()
    for i in range(4):
        hub.publish("position", {"n": i})
    assert [q.get_nowait() for _ in range(q.qsize())] == [{"type": "resync", "data": None},
                                                        {"type": "position", "data": {"n": 3}}]
