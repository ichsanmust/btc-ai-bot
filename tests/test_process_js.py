"""Logika murni halaman Proses (process-logic.js, qualityGovernor) dijalankan dengan node; dilewati bila node tidak ada."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "bot" / "web" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node tidak terpasang")


@pytest.fixture
def js(tmp_path):
    for name in ("process-logic.js", "labels.js", "scene-common.js"):
        shutil.copy(STATIC / name, tmp_path / name)
    (tmp_path / "package.json").write_text('{"type": "module"}')

    def run(body: str):
        (tmp_path / "t.js").write_text(
            'import * as L from "./process-logic.js";\nimport * as S from "./scene-common.js";\n'
            f"const out = (() => {{ {body} }})();\nconsole.log(JSON.stringify(out));\n")
        done = subprocess.run([NODE, str(tmp_path / "t.js")], capture_output=True, text=True, timeout=30)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)
    return run


def test_price_minutes_merge_and_do_not_push_out_events(js):
    out = js("""
      const events = [{key: "old", ts: 10}, {key: "mid", ts: 6030}];
      const prices = Array.from({length: 200}, (_, m) => ({minute: m + 1, ts: (m + 1) * 60, count: 2}));
      return L.timelineList(events, prices).map((r) => [r.key, r.title ?? ""]);
    """)
    # menit 101..200 digabung (setelah "mid"), menit 1..100 digabung (antara "mid" dan "old")
    assert out == [["p101", "200 harga diterima"], ["mid", ""], ["p1", "200 harga diterima"], ["old", ""]]


def test_price_rows_are_capped_separately(js):
    out = js("""
      const events = Array.from({length: 60}, (_, i) => ({key: "e" + i, ts: i * 120 + 90}));
      const prices = Array.from({length: 60}, (_, i) => ({minute: i * 2, ts: i * 120, count: 1}));
      const rows = L.timelineList(events, prices);
      return [rows.length, rows.filter((r) => r.tone === "price").length, rows.filter((r) => r.tone !== "price").length];
    """)
    assert out == [50, 5, 45]


def test_response_overtaken_by_run_message_keeps_current_run(js):
    out = js("""
      const t = L.messageTracker();
      const first = t.since();
      const calm = first();
      const second = t.since();
      t.note();
      const raced = second();
      return [calm, raced, L.pickRun("live", "stale", raced), L.pickRun("live", "fresh", calm), L.pickRun(null, "db", true)];
    """)
    assert out == [False, True, "live", "fresh", "db"]


def test_past_schedule_refetch_is_spaced(js):
    out = js("""
      const base = {now: 10000, fetchedAt: 5000, hidden: false, inFlight: 0};
      return [base, {...base, fetchedAt: 5001}, {...base, hidden: true}, {...base, inFlight: 1}].map(L.mayRefetchPast);
    """)
    assert out == [True, False, False, False]


def test_same_check_from_database_is_not_listed_twice(js):
    out = js("""
      const live = {kind: "entry", trigger: "HOUR_CLOSE", started_ts: 3600, ended_ts: 3620};
      const db = {kind: "entry", trigger: "HOUR_CLOSE", started_ts: 3605, ended_ts: 3605, from_db: true};
      const next = {...live, started_ts: 7200, ended_ts: 7220};
      const count = (...list) => { const m = new Map(); list.forEach((r) => L.rememberRun(m, r)); return [...m.values()]; };
      return [count(live, db).map((r) => r.started_ts), count(db, live).map((r) => r.started_ts),
        count(db, next).length, count(live, next).length, count({...live, ended_ts: null}).length];
    """)
    assert out == [[3600], [3600], 2, 2, 0]


def test_raw_codes_become_plain_words(js):
    out = js("""
      return [L.plain("NO_TRADE"), L.plain("HOLD"), L.plain("NO_TRADE - tren lemah"),
        L.plain("#3 LONG tahan (HOUR_CLOSE). Position Manager: HOLD dulu"), L.plain("Hanya LONG")];
    """)
    assert out == ["Tidak masuk posisi", "Tahan posisi", "Tidak masuk posisi. tren lemah",
                   "#3 LONG tahan (cek per jam). Position Manager: Tahan posisi dulu", "Hanya LONG"]


def test_quality_drops_when_slow_and_recovers(js):
    out = js("""
      const step = S.qualityGovernor();
      const run = (fps, n) => Array.from({length: n}, () => step(fps)).filter(Boolean);
      return [run(3, 9), run(12, 2), run(30, 4), run(30, 1), run(12, 2), run(30, 5), run(30, 5)];
    """)
    assert out == [[], ["down"], [], ["up"], ["down"], [], ["up"]]


def test_orbits_are_centred_and_never_clipped(js):
    out = js("""
      const t = Math.tan((S.FOV * Math.PI) / 360), sin = Math.sin(S.ELEVATION), cos = Math.cos(S.ELEVATION);
      let worst = 0, off = 0;
      for (const aspect of [1.2, 1.7, 3]) {
        const { d } = S.fitView(aspect);
        for (let turn = 0; turn < 6.3; turn += 0.2) {
          const c = S.centerAt(turn, d);
          let low = 9, high = -9;
          for (const o of S.ORBITS) for (let i = 0; i < 180; i++) {
            const [x, y, z] = S.onRing(o, (i / 180) * Math.PI * 2);
            const zr = z * Math.cos(turn) - x * Math.sin(turn), xr = x * Math.cos(turn) + z * Math.sin(turn);
            const f = 1 / ((d - (y * sin + zr * cos)) * t);
            const ny = (y * cos - zr * sin) * f - c;
            low = Math.min(low, ny); high = Math.max(high, ny);
            worst = Math.max(worst, Math.abs(ny), Math.abs(xr * f) / aspect);
          }
          off = Math.max(off, Math.abs(high + low));
        }
      }
      return [worst, off];
    """)
    assert out[0] < 0.97 and out[1] < 0.01
