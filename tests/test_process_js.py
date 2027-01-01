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
            'import * as L from "./process-logic.js";\nimport * as S from "./scene-common.js";\nimport { decisionVerdict, moveResult, newPromptNote, pageNumbers, planStatus, foldTrail, reducedText, reportVerdict, FOLLOW, periodSummary } from "./labels.js";\n'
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


def test_normal_stop_is_not_an_error(js):
    out = js("""
      const s = (id, text, state = "stop") => ({id, text, state});
      return [s("entry", "NO_TRADE"), s("trend", "4h UP, 1d DOWN tidak searah"), s("entry", "AI gagal menjawab"),
        s("trend", "Berhenti karena error"), s("guard", "R:R 1,2 di bawah minimal 1,5"), s("entry", "NO_TRADE", "pass"),
      ].map(L.isCalmStop);
    """)
    assert out == [True, True, False, False, False, False]


def test_orbit_labels_avoid_balls_and_other_labels(js):
    out = js("""
      const w = 60;
      const items = [];
      for (let i = 0; i < 400; i++) {  // empat bola di orbit berbeda, letaknya disebar tetap
        items.push([1.3, 2.1, 3.7, 5.2].map((k, n) => ({x: 170 + (50 + n * 35) * Math.cos(i * k), w, r: 6,
          y: 160 + (20 + n * 20) * Math.sin(i * k)})));
      }
      let outside = 0, covered = 0;
      for (const four of items) {
        const at = S.placeLabels(four, 350, 320);
        at.forEach((p, i) => {
          if (p.left < 0 || p.left + w > 350 || p.top < 0 || p.top + 18 > 320) outside += 1;
          const hit = (l, t, bw, bh) => p.left < l + bw && l < p.left + w && p.top < t + bh && t < p.top + 18;
          if (four.some((b, k) => k !== i && hit(b.x - 6, b.y - 6, 12, 12))
            || at.some((q, k) => k !== i && hit(q.left, q.top, w, 18))) covered += 1;
        });
      }
      return [S.placeLabels([{x: 100, y: 50, r: 5, w}], 300, 200), outside, covered];
    """)
    assert out[0] == [{"left": 110, "top": 41}]
    assert out[1] == 0
    assert out[2] <= 16  # dari 1600 nama: hanya saat bola-bolanya sendiri berimpit


def test_every_orbit_has_its_own_color_and_name(js):
    out = js("return S.ORBITS.map((o) => [o.color, o.label]);")
    assert len(out) == 5 and len({c for c, _ in out}) == 5 and len({n for _, n in out}) == 5
    shell = (STATIC / "shell.js").read_text()
    assert all(f"{c}:" in shell for c, _ in out)


def test_runs_of_the_two_accounts_are_separate_rows(js):
    out = js("""
      const ai = {account: "AI", kind: "manage", trigger: "HOUR_CLOSE", started_ts: 3600, ended_ts: 3620};
      const aip = {...ai, account: "AIP"};
      const db = {...aip, started_ts: 3605, ended_ts: 3605, from_db: true};
      const count = (...list) => { const m = new Map(); list.forEach((r) => L.rememberRun(m, r)); return [...m.values()]; };
      return [count(ai, aip).map((r) => r.account), count(ai, db).length, count(aip, db).length, count(db, aip).length];
    """)
    assert out == [["AI", "AIP"], 2, 1, 1]


def test_planner_codes_become_plain_words(js):
    out = js("""
      return [L.plain("REPLACE"), L.plain("KEEP"), L.plain("NONE"), L.plain("ADD"), L.plain("KEEP - struktur sama"),
        L.plain("AI Perencana: NONE (M15_CLOSE, PLAN_MOVE, PLAN_START)"), L.plain("ADDED KEEPER NONE_X")];
    """)
    assert out == ["Rencana baru", "Rencana dipertahankan", "Tidak ada peluang", "Tambah posisi",
                   "Rencana dipertahankan. struktur sama",
                   "AI Perencana: Tidak ada peluang (cek tiap 15 menit, harga bergerak jauh dari rencana, rencana pertama)",
                   "ADDED KEEPER NONE_X"]


def test_trigger_words_match_the_server(js):
    from bot.web.process import TRIGGER_LABEL
    assert js("return L.TRIGGER_LABEL;") == TRIGGER_LABEL


def test_planner_without_a_chance_is_a_calm_stop(js):
    out = js("""
      const s = (id, text) => ({id, text, state: "stop"});
      return [s("plan", "NONE"), s("plan", "AI gagal menjawab"), s("confirm", "Berhenti karena error"),
        s("guard", "R:R 1,2 di bawah minimal 1,5"), s("brake", "batas entry harian tercapai")].map(L.isCalmStop);
    """)
    assert out == [True, False, False, False, False]


def test_five_orbit_names_stay_apart_on_every_screen(js):
    # ukuran canvas ruang kontrol: HP tegak, HP mendatar, tablet tegak, laptop 1280 dan 1440
    out = js("""
      const t = Math.tan((S.FOV * Math.PI) / 360), sin = Math.sin(S.ELEVATION), cos = Math.cos(S.ELEVATION);
      const names = {"5m": 46, spike: 60, "15m": 62, "1h": 14, "4h": 15};  // lebar nama 12px
      const spike = S.ORBITS.findIndex((o) => o.job === "spike"), plan = S.ORBITS.findIndex((o) => o.job === "15m");
      const result = [];
      for (const [w, h] of [[369, 230], [812, 230], [768, 320], [612, 340], [692, 340]]) {
        const { d } = S.fitView(w / h), focal = h / 2 / t;
        let covered = 0, total = 0, close = 9;
        for (let turn = 0; turn < 6.28; turn += 0.21) {
          const shift = S.centerAt(turn, d);
          for (let now = 0; now < 14400; now += 97) {
            const balls = S.ORBITS.map((o) => {
              const [x, y, z] = S.onRing(o, S.orbitAngle(now, o.every, o.phase));
              const xr = x * Math.cos(turn) + z * Math.sin(turn), zr = z * Math.cos(turn) - x * Math.sin(turn);
              const f = focal / (d - (y * sin + zr * cos));
              return { x: w / 2 + xr * f, y: (h * (1 + shift)) / 2 - (y * cos - zr * sin) * f,
                r: (o.main ? 0.13 : 0.09) * f, w: names[o.job] };
            });
            const at = S.placeLabels(balls, w, h);
            const a = balls[spike], b = balls[plan];
            close = Math.min(close, Math.hypot(a.x - b.x, a.y - b.y) - a.r - b.r);
            at.forEach((p, i) => {
              total += 1;
              if (at.some((q, k) => k !== i && p.left < q.left + balls[k].w && q.left < p.left + balls[i].w
                && p.top < q.top + 18 && q.top < p.top + 18)) covered += 1;
            });
          }
        }
        result.push([covered / total, close]);
      }
      return result;
    """)
    for overlap, gap in out:
        assert overlap < 0.01, out
        assert gap > 0, out


def test_plan_status_says_what_became_of_the_scenario(js):
    out = js("""
      const of = (outcome, status = "ACCEPTED") => { const p = planStatus({status, outcome}); return p && [p.badge, p.label, p.note]; };
      return [of({state: "ENTERED", trade_id: 18}), of({state: "WAITING"}), of({state: "ARMED"}),
        of({state: "DROPPED", end_text: "bot dimulai ulang"}), of({state: "EXPIRED", end_text: null}),
        of(null), of(null, "REJECTED"), of(undefined, "NO_ACTION"),
        of({state: "KEPT", plan_at: "17:00"}, "NO_ACTION")];
    """)
    assert out == [["ACCEPTED", "Jadi posisi #18", ""], ["OPEN", "Menunggu", ""], ["OPEN", "Menunggu", ""],
                   ["NO_ACTION", "Berakhir", "Berakhir tanpa posisi: bot dimulai ulang"],
                   ["NO_ACTION", "Berakhir", "Berakhir tanpa posisi: kedaluwarsa"], None, None, None,
                   ["NO_ACTION", "Diteruskan", "Rencana pukul 17:00 tetap dipakai"]]


def test_report_verdict_sentences(js):
    base = '{trades: 5, target_trades: 30, verdict: "%s"}'
    text = {v: js(f"return reportVerdict({base % v});") for v in
            ("few", "no_fee", "no_peer", "continue", "not_yet")}
    assert text["few"] == "Belum bisa dinilai, baru 5 dari 30 trade"
    assert text["no_peer"] == "Belum bisa dinilai, akun AI belum punya trade di tanggal yang sama"
    assert text["continue"].startswith("Layak dilanjutkan") and "paper" in text["continue"]
    assert text["not_yet"].startswith("Belum layak")
    assert text["no_fee"].startswith("Belum bisa dinilai")


def test_decision_report_sentences(js):
    d = '{verdict: "%s", min_results: 20, groups: {ENTERED: {trades: 4}, BASELINE: {trades: 7}}}'
    assert js(f"return decisionVerdict({d % 'few'});") == "Data belum cukup, baru 4 hasil AI dan 7 hasil pembanding dari 20"
    assert js(f"return decisionVerdict({d % 'worse'});").startswith("Skenario AI belum lebih baik")
    out = js("""return [
      moveResult({result: "CAUGHT", side: "SHORT", trade_id: 7}),
      moveResult({result: "WRONG_SIDE", side: "SHORT", trade_id: 7}),
      moveResult({result: "REJECTED", side: "LONG", reason: "R:R kurang"}),
      moveResult({result: "MISSED", side: "LONG", reason: null}),
    ];""")
    assert out == ["Tertangkap, SHORT #7", "Salah arah, LONG #7", "Ditolak, R:R kurang", "Terlewat, sebabnya tidak tercatat"]


def test_new_prompt_note_separates_old_and_new_trades(js):
    assert js("return newPromptNote({trades: 0, avg_r_mexc: null}, 10);") == \
        "Belum ada trade selesai dengan instruksi rencana baru (letak harga di rentang 24 jam). 10 trade memakai instruksi lama."
    assert js("return newPromptNote({trades: 3, avg_r_mexc: -0.125}, 13);") == \
        "3 trade memakai instruksi rencana baru (letak harga di rentang 24 jam), rata-rata −0.13R dengan fee MEXC. 10 trade memakai instruksi lama."


def test_page_numbers_stay_short(js):
    assert js("return [pageNumbers(1, 1), pageNumbers(2, 5), pageNumbers(1, 7)];") == [[1], [1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 6, 7]]
    assert js("return [pageNumbers(1, 20), pageNumbers(4, 20), pageNumbers(10, 20), pageNumbers(17, 20), pageNumbers(20, 20)];") == [
        [1, 2, 3, 4, 5, None, 20], [1, 2, 3, 4, 5, None, 20], [1, None, 9, 10, 11, None, 20],
        [1, None, 16, 17, 18, 19, 20], [1, None, 16, 17, 18, 19, 20]]


def test_reduced_size_is_said_in_plain_words(js):
    d = '{risk_pct: 0.5, own_pct: 1, other: "SPK", other_pct: 1.0021, limit_pct: 1.5}'
    assert js(f"return [reducedText({d}), reducedText(undefined)];") == [
        "Ukuran dikurangi, risiko 0.50% dari 1%. Batas gabungan 1.5%, Lonjakan sedang berisiko 1.00%.", ""]


def test_the_same_category_list_as_the_server(js):
    from bot.models import FOLLOW_CATEGORIES
    assert js("return FOLLOW;") == list(FOLLOW_CATEGORIES)


def test_period_summary_lists_what_will_end(js):
    out = js("""const planner = {version: {number: 2, trades: 3}}, spike = {version: {number: 1, trades: 1}};
      const fresh = {version: {number: 1, trades: 0}};
      const positions = {AI: {id: 5, side: "LONG", status: "OPEN", unrealized_r: -0.314}, AIP: null,
                         T1: {id: 6, side: "SHORT", status: "PENDING", unrealized_r: 0}};
      return [periodSummary({positions, planner, spike}), periodSummary({positions: {AI: null}, planner: fresh, spike: fresh})];""")
    assert out[0][1:3] == ["AI LONG #5, sekarang \u22120.31R", "T1 SHORT #6, order menunggu"] and "AI Perencana masuk versi 3, Lonjakan masuk versi 2." in out[0][3]
    assert len(out[1]) == 2 and out[1][0].startswith("Tidak ada posisi") and "versi" not in out[1][1]


def test_trailing_of_a_spike_trade_is_one_row(js):
    out = js("""
      const sl = (ts, old, now, actor = "Trailing Stop") => ({ts, kind: "SL_MOVED", actor, detail: {old, new: now}});
      const events = [{ts: 0, kind: "FILLED", actor: "Paper Broker", detail: {}}, sl(1, 10, 11), sl(2, 11, 12), sl(3, 12, 14),
                      {ts: 4, kind: "TRAIL", actor: "Paper Broker", detail: {}}];
      const row = (e) => [e.ts, e.kind, e.detail.old ?? null, e.detail.new ?? null, e.moves ?? null];
      return [foldTrail(events, {category: "SPIKE"}).map(row), foldTrail(events, {category: "PLAN"}).length];""")
    assert out == [[[0, "FILLED", None, None, None], [3, "SL_MOVED", 10, 14, 3], [4, "TRAIL", None, None, None]], 5]
