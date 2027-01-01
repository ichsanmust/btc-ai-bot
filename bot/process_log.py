"""ProcessLog: in-memory record of what the bot is doing now (decision stages, timed jobs, recent events),
for the Proses page. Purely observational: nothing here feeds back into a trading decision."""
from __future__ import annotations

import logging
import threading
from collections import deque

log = logging.getLogger(__name__)

# Urutan sama dengan urutan pemeriksaan di AIRunner.
STAGES = (("brake", "Daily Brake"), ("data", "Data pasar"), ("trend", "Filter tren"), ("entry", "Entry Agent"),
          ("plan", "AI Perencana"), ("confirm", "Konfirmasi 15 menit"), ("guard", "Risk Guard"),
          ("manage", "Position Manager"))
NOT_MINE = {"AI": ("plan", "confirm"), "AIP": ("trend", "entry"),
            "SPK": tuple(sid for sid, _ in STAGES)}  # tahap yang tidak dimiliki akun itu; Lonjakan tanpa AI
# Tahap yang tidak pernah dilewati sebuah jenis pengecekan: langsung "skip", bukan "wait".
UNUSED = {"entry": ("manage",), "manage": ("brake", "trend", "entry", "plan", "confirm"),
          "plan": ("confirm", "manage"), "confirm": ("data", "plan", "manage")}
MAX_EVENTS = 50


def stages_of(account: str) -> tuple[tuple[str, str], ...]:
    return tuple(st for st in STAGES if st[0] not in NOT_MINE.get(account, ()))


def trace_call(trace, method: str, *args) -> None:
    """Call a trace method; a broken trace must never reach the trading path."""
    try:
        getattr(trace, method)(*args)
    except Exception:
        log.exception("process log %s failed", method)


class ProcessLog:
    """Stage state: wait -> run -> pass | stop | skip, one run per AI account: two accounts can be checked at the same
    time. Locked: web threads read while the bot loop writes."""

    def __init__(self, hub=None):
        self._hub = hub
        self._lock = threading.Lock()
        self._runs: dict[str, dict] = {}
        self._jobs: dict[str, dict] = {}
        self._events: deque[dict] = deque(maxlen=MAX_EVENTS)

    def begin(self, kind: str, trigger: str, now: int, account: str = "AI") -> None:
        with self._lock:
            self._runs[account] = {
                "account": account, "kind": kind, "trigger": trigger, "started_ts": now, "ended_ts": None,
                "stages": {sid: {"state": "skip" if sid in UNUSED.get(kind, ()) else "wait", "text": "", "ts": None}
                           for sid, _ in stages_of(account)}}
            data = self._copy(self._runs[account])
        self._publish({"run": data})

    def stage(self, id: str, state: str, text: str, now: int, account: str = "AI") -> None:
        with self._lock:
            run = self._runs.get(account)
            if run is None:
                return
            run["stages"][id] = {"state": state, "text": text, "ts": now}
        self._publish({"stage": {"id": id, "state": state, "text": text, "ts": now, "account": account}})

    def end(self, now: int, account: str = "AI") -> None:
        """Close the run: unvisited stages were skipped; one still running was cut short by an error."""
        with self._lock:
            run = self._runs.get(account)
            if run is None:
                return
            run["ended_ts"] = now
            for st in run["stages"].values():
                if st["state"] == "wait":
                    st["state"] = "skip"
                elif st["state"] == "run":
                    st.update(state="stop", text="Berhenti karena error", ts=now)
            data = self._copy(run)
        self._publish({"run": data})

    def job(self, name: str, now: int, ok: bool) -> None:
        with self._lock:
            self._jobs[name] = {"last_ts": now, "ok": ok}
        self._publish({"job": {"name": name, "last_ts": now, "ok": ok}})

    def event(self, kind: str, text: str, now: int, account: str | None = None) -> None:
        """kind: job | ai | rule | order | setting | scenario (its own row even when a run covers its time). account: whose event it is, None when it is nobody's."""
        ev = {"kind": kind, "text": text, "ts": now, "account": account}
        with self._lock:
            self._events.appendleft(ev)
        self._publish({"event": dict(ev)})

    def snapshot(self) -> dict:
        with self._lock:
            return {"runs": {k: self._copy(r) for k, r in self._runs.items()}, "jobs": {k: dict(v) for k, v in self._jobs.items()},
                    "events": [dict(e) for e in self._events]}

    @staticmethod
    def _copy(run: dict) -> dict:
        return run | {"stages": {k: dict(v) for k, v in run["stages"].items()}}

    def _publish(self, data: dict) -> None:
        if self._hub is None:
            return
        try:
            self._hub.publish("trace", data)
        except Exception:
            log.exception("process log publish failed")
