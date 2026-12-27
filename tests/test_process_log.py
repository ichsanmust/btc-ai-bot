from bot.process_log import ProcessLog


class Hub:
    def __init__(self):
        self.msgs = []

    def publish(self, type, data):
        self.msgs.append((type, data))


def test_stages_reset_and_unvisited_become_skipped():
    p = ProcessLog()
    p.begin("entry", "HOUR_CLOSE", 100)
    p.stage("brake", "stop", "3 rugi berturut", 101)
    p.end(102)
    run = p.snapshot()["run"]
    assert run["stages"]["brake"] == {"state": "stop", "text": "3 rugi berturut", "ts": 101}
    assert run["stages"]["entry"]["state"] == "skip" and run["ended_ts"] == 102
    p.begin("manage", "HOUR_CLOSE", 200)
    run = p.snapshot()["run"]
    assert run["kind"] == "manage" and run["ended_ts"] is None
    assert {k: st["state"] for k, st in run["stages"].items()} == {
        "brake": "skip", "data": "wait", "trend": "skip", "entry": "skip", "guard": "wait", "manage": "wait"}


def test_stage_cut_short_by_error_is_stopped():
    p = ProcessLog()
    p.begin("entry", "HOUR_CLOSE", 1)
    p.stage("data", "run", "", 2)
    p.end(3)
    assert p.snapshot()["run"]["stages"]["data"] == {"state": "stop", "text": "Berhenti karena error", "ts": 3}


def test_keeps_last_50_events_newest_first():
    p = ProcessLog()
    for i in range(60):
        p.event("job", str(i), i)
    ev = p.snapshot()["events"]
    assert len(ev) == 50 and ev[0]["text"] == "59"


def test_snapshot_and_messages_are_copies():
    hub = Hub()
    p = ProcessLog(hub)
    p.begin("entry", "HOUR_CLOSE", 1)
    snap = p.snapshot()
    p.stage("brake", "pass", "Lolos", 2)
    assert snap["run"]["stages"]["brake"]["state"] == "wait"
    assert hub.msgs[0][1]["run"]["stages"]["brake"]["state"] == "wait"
    assert hub.msgs[1] == ("trace", {"stage": {"id": "brake", "state": "pass", "text": "Lolos", "ts": 2}})


def test_broken_hub_never_raises():
    class Broken:
        def publish(self, *a):
            raise RuntimeError("x")

    p = ProcessLog(Broken())
    p.begin("entry", "HOUR_CLOSE", 1)
    p.stage("data", "pass", "", 1)
    p.job("1h", 1, True)
    p.event("ai", "", 1)
    p.end(1)
    assert p.snapshot()["jobs"] == {"1h": {"last_ts": 1, "ok": True}}
