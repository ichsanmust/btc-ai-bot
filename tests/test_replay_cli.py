"""CLI replay: windows, run (validasi data, konfirmasi, end-to-end), report, compare. Tanpa LLM asli dan tanpa jaringan."""
import json
from dataclasses import dataclass

import pytest

import bot.replay.cli as cli
from bot.models import LLMConnection
from test_replay_driver import trend_allows_long  # noqa: F401  (autouse fixture)
from test_replay_driver import BASE, H, START, ScriptedLLM, env, long_at, make_series, wiggle


@dataclass(frozen=True)
class FakeWindow:
    name: str
    regime: str
    start: int
    end: int


def boom_factory(_env):
    raise AssertionError("LLM tidak boleh dibuat")


def _setup(monkeypatch, names=("w1",), hours=6):
    wins = [FakeWindow(n, "TREND_UP", START, START + hours * H) for n in names]
    series = make_series(hours + 6, lambda dt: BASE + wiggle(dt, 100) + dt / H * 900)
    monkeypatch.setattr(cli, "load_windows", lambda *a, **k: wins)
    monkeypatch.setattr(cli, "load_series", lambda *a, **k: series)


def _args(tmp_path, *extra):
    return ["run", "--label", "uji", "--no-mask", "--seed", "1", "--model", "m-uji",
            "--data-dir", str(tmp_path / "bin"), "--out-dir", str(tmp_path / "out"), *extra]


def _env():
    return env(llm_model="m-env")


def test_windows_lists_committed_windows(capsys):
    assert cli.main(["windows"]) == 0
    out = capsys.readouterr().out
    assert "naik-1" in out and "volatil-1" in out and "TREND_UP" in out and "skor" in out


def test_run_stops_with_clear_message_when_data_missing(tmp_path, capsys):
    (tmp_path / "bin").mkdir()
    code = cli.main(_args(tmp_path, "--yes"), llm_factory=boom_factory, env=_env())
    assert code == 2
    out = capsys.readouterr().out
    assert "data/binance" in out and "Traceback" not in out
    assert not (tmp_path / "out").exists()


def test_run_asks_confirmation_and_aborts_on_no(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch)
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    assert cli.main(_args(tmp_path), llm_factory=boom_factory, env=_env()) == 1
    out = capsys.readouterr().out
    assert "panggilan" in out and "Dibatalkan" in out
    assert not (tmp_path / "out").exists()


def _run(monkeypatch, tmp_path, label, llm, *extra, names=("w1",)):
    _setup(monkeypatch, names)
    args = _args(tmp_path, "--yes", *extra)
    args[args.index("uji")] = label
    assert cli.main(args, llm_factory=lambda e: llm, env=_env()) == 0
    return next(p for p in (tmp_path / "out").iterdir() if p.name.endswith(f"-{label}"))


def test_run_end_to_end_with_scripted_llm(monkeypatch, tmp_path):
    run_dir = _run(monkeypatch, tmp_path, "uji", ScriptedLLM(entry=long_at(1.0, 2.0, once=True)),
                   "--settings", _settings_file(tmp_path))
    meta = json.loads((run_dir / "meta.json").read_text())
    w = meta["windows"][0]
    assert meta["label"] == "uji" and meta["model"] == "m-uji" and meta["masked"] is False and meta["seed"] == 1
    assert meta["commit"] and isinstance(meta["dirty"], bool)
    assert meta["settings"]["llm_model"] == "m-uji" and meta["settings"]["max_hold_hours"] == 4
    assert w["mask"] == {"time_shift": 0, "price_factor": 1.0} and w["calls"] > 0
    assert w["ended_ts"] >= w["start"] and (run_dir / w["db"]).exists()
    assert (run_dir / "report.html").read_text().lower().startswith("<!doctype html>")


def _settings_file(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"max_hold_hours": 4}))
    return str(p)


def test_run_uses_named_connection_from_bot_database(monkeypatch, tmp_path, capsys):
    llm = ScriptedLLM()
    conn = LLMConnection(name="DeepInfra", kind="openai", base_url="https://x.com/v1", model="m-koneksi", thinking="off")
    seen = []

    def fake(url, name=None):
        seen.append(name)
        return conn, llm
    monkeypatch.setattr(cli.llm_connections, "open_from_db", fake)
    _setup(monkeypatch)
    args = [a for a in _args(tmp_path, "--yes", "--max-calls", "1", "--connection", "DeepInfra") if a not in ("--model", "m-uji")]
    assert cli.main(args, env=_env()) == 0
    run_dir = next((tmp_path / "out").iterdir())
    meta = json.loads((run_dir / "meta.json").read_text())
    assert (meta["connection"], meta["model"]) == ("DeepInfra", "m-koneksi")
    assert meta["connection_setup"] == {"kind": "openai", "base_url": "https://x.com/v1", "thinking": "off"}
    resume = ["run", "--resume", str(run_dir), "--yes", "--data-dir", str(tmp_path / "bin")]
    conn.base_url = "https://y.com/v1"  # koneksi diubah sejak run lama
    assert cli.main(resume, env=_env()) == 2 and "berbeda" in capsys.readouterr().out
    conn.base_url = "https://x.com/v1"
    assert cli.main(resume, env=_env()) == 0
    assert seen == ["DeepInfra"] * 3


def test_run_without_active_connection_stops_cleanly(monkeypatch, tmp_path, capsys):
    def none(url, name=None):
        raise cli.llm_connections.NotReady("belum ada koneksi LLM aktif; isi di Setting")
    monkeypatch.setattr(cli.llm_connections, "open_from_db", none)
    _setup(monkeypatch)
    assert cli.main(_args(tmp_path, "--yes"), env=_env()) == 2
    assert "belum ada koneksi" in capsys.readouterr().out


def test_max_calls_skips_later_windows_but_reports(monkeypatch, tmp_path):
    run_dir = _run(monkeypatch, tmp_path, "cap", ScriptedLLM(), "--max-calls", "1", names=("w1", "w2"))
    meta = json.loads((run_dir / "meta.json").read_text())
    assert [w["name"] for w in meta["windows"]] == ["w1"]
    assert meta["windows"][0]["stopped"] == "max_calls"
    assert "dihentikan" in (run_dir / "report.html").read_text()


def test_report_rebuilds_identically_and_compare_writes_html(monkeypatch, tmp_path, capsys):
    a = _run(monkeypatch, tmp_path, "a", ScriptedLLM(entry=long_at(1.0, 2.0, once=True)),
             "--settings", _settings_file(tmp_path))
    b = _run(monkeypatch, tmp_path, "b", ScriptedLLM())
    before = (a / "report.html").read_text()
    (a / "report.html").unlink()
    assert cli.main(["report", str(a), "--data-dir", str(tmp_path / "bin")]) == 0
    assert (a / "report.html").read_text() == before
    out_dir = tmp_path / "out"
    assert cli.main(["compare", str(a), str(b), "--out-dir", str(out_dir),
                     "--data-dir", str(tmp_path / "bin")]) == 0
    html = (out_dir / f"compare-{a.name}-vs-{b.name}.html").read_text()
    assert "Perbandingan replay" in html


def test_report_missing_meta_exits_2(tmp_path, capsys):
    assert cli.main(["report", str(tmp_path)]) == 2


def test_per_window_counts_are_deltas_and_header_total_is_global(monkeypatch, tmp_path):
    llm = ScriptedLLM()
    run_dir = _run(monkeypatch, tmp_path, "dua", llm, names=("w1", "w2"))
    meta = json.loads((run_dir / "meta.json").read_text())
    calls = [w["calls"] for w in meta["windows"]]
    assert len(calls) == 2 and all(c > 0 for c in calls)
    assert sum(calls) == len(llm.prompts)
    assert sum(w["prompt_tokens"] for w in meta["windows"]) == 100 * len(llm.prompts)
    assert sum(w["completion_tokens"] for w in meta["windows"]) == 20 * len(llm.prompts)
    assert f"Panggilan LLM: {len(llm.prompts)} " in (run_dir / "report.html").read_text()


def test_meta_written_per_window_and_partial_report_on_error(monkeypatch, tmp_path):
    _setup(monkeypatch, ("w1", "w2"))
    real = cli.run_window
    seen = []

    async def flaky(w, *a, **k):
        if w.name == "w2":
            raise RuntimeError("meledak")
        seen.append(w.name)
        return await real(w, *a, **k)
    monkeypatch.setattr(cli, "run_window", flaky)
    with pytest.raises(RuntimeError):
        cli.main(_args(tmp_path, "--yes"), llm_factory=lambda e: ScriptedLLM(), env=_env())
    run_dir = next((tmp_path / "out").iterdir())
    meta = json.loads((run_dir / "meta.json").read_text())
    assert [w["name"] for w in meta["windows"]] == ["w1"]
    assert (run_dir / "report.html").exists()
    (run_dir / "report.html").unlink()
    assert cli.main(["report", str(run_dir), "--data-dir", str(tmp_path / "bin")]) == 0
    assert (run_dir / "report.html").exists()


def test_meta_records_trading_env_and_report_shows_it(monkeypatch, tmp_path):
    run_dir = _run(monkeypatch, tmp_path, "env", ScriptedLLM())
    meta = json.loads((run_dir / "meta.json").read_text())
    assert set(meta["env"]) == set(cli.ENV_KEYS) and meta["env"]["taker_fee_pct"] == _env().taker_fee_pct
    assert "taker_fee_pct" in (run_dir / "report.html").read_text()


def test_mask_depends_on_seed_and_window_not_position(monkeypatch, tmp_path):
    calls = []
    RealMask = cli.Mask

    class SpyMask(RealMask):
        @staticmethod
        def random(seed, start):
            calls.append((seed, start))
            return RealMask(0, 1.0)
    monkeypatch.setattr(cli, "Mask", SpyMask)
    _setup(monkeypatch, ("w1", "w2"))
    args = ["run", "--label", "m", "--seed", "7", "--model", "m", "--yes", "--windows", "w2",
            "--data-dir", str(tmp_path / "bin"), "--out-dir", str(tmp_path / "out")]
    assert cli.main(args, llm_factory=lambda e: ScriptedLLM(), env=_env()) == 0
    assert calls == [(7, START)]


def test_unknown_settings_key_rejected_before_prompt_and_llm(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch)
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"max_hold_hours": 4, "tidak_ada": 1}))
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("tidak boleh bertanya"))
    assert cli.main(_args(tmp_path, "--settings", str(p)), llm_factory=boom_factory, env=_env()) == 2
    assert "tidak_ada" in capsys.readouterr().out
    assert not (tmp_path / "out").exists()


# ---- --resume ---------------------------------------------------------------------------------
def _trades(db):
    import sqlite3
    with sqlite3.connect(db) as c:
        return c.execute("select account, side, entry_price, exit_price, status from trades order by id").fetchall()


def test_resume_mid_window_uses_cache_and_matches_full_run(monkeypatch, tmp_path):
    full = _run(monkeypatch, tmp_path, "penuh", ScriptedLLM(entry=long_at(1.0, 2.0)), names=("w1", "w2"))
    full_meta = json.loads((full / "meta.json").read_text())
    total = sum(w["calls"] for w in full_meta["windows"])

    part = _run(monkeypatch, tmp_path, "putus", ScriptedLLM(entry=long_at(1.0, 2.0)), "--max-calls", "3",
                names=("w1", "w2"))
    assert json.loads((part / "meta.json").read_text())["windows"][0]["stopped"] == "max_calls"

    inner = ScriptedLLM(entry=long_at(1.0, 2.0))
    assert cli.main(["run", "--resume", str(part), "--yes", "--data-dir", str(tmp_path / "bin")],
                    llm_factory=lambda e: inner, env=_env()) == 0
    meta = json.loads((part / "meta.json").read_text())
    assert [w["name"] for w in meta["windows"]] == ["w1", "w2"]
    assert all(w["stopped"] is None for w in meta["windows"])
    assert len(inner.prompts) == total - 3
    assert sum(w["calls"] for w in meta["windows"]) == total
    assert meta["label"] == "putus" and meta["resumed"] == 1
    for name in ("w1.db", "w2.db"):
        assert _trades(part / name) == _trades(full / name)
    assert (part / "report.html").exists()


def test_resume_skips_finished_windows(monkeypatch, tmp_path):
    _setup(monkeypatch, ("w1", "w2"))
    real = cli.run_window

    async def stop_at_w2(w, *a, **k):
        if w.name == "w2":
            raise KeyboardInterrupt
        return await real(w, *a, **k)
    monkeypatch.setattr(cli, "run_window", stop_at_w2)
    with pytest.raises(KeyboardInterrupt):
        cli.main(_args(tmp_path, "--yes"), llm_factory=lambda e: ScriptedLLM(), env=_env())
    run_dir = next((tmp_path / "out").iterdir())
    w1_db = (run_dir / "w1.db").read_bytes()
    monkeypatch.setattr(cli, "run_window", real)
    seen = []

    async def spy(w, *a, **k):
        seen.append(w.name)
        return await real(w, *a, **k)
    monkeypatch.setattr(cli, "run_window", spy)
    assert cli.main(["run", "--resume", str(run_dir), "--yes", "--data-dir", str(tmp_path / "bin")],
                    llm_factory=lambda e: ScriptedLLM(), env=_env()) == 0
    assert seen == ["w2"]
    assert (run_dir / "w1.db").read_bytes() == w1_db
    assert [w["name"] for w in json.loads((run_dir / "meta.json").read_text())["windows"]] == ["w1", "w2"]


def test_resume_refuses_other_commit(monkeypatch, tmp_path, capsys):
    run_dir = _run(monkeypatch, tmp_path, "lama", ScriptedLLM(), "--max-calls", "1")
    meta = json.loads((run_dir / "meta.json").read_text())
    meta["commit"] = "beda"
    (run_dir / "meta.json").write_text(json.dumps(meta))
    assert cli.main(["run", "--resume", str(run_dir), "--yes"], llm_factory=boom_factory, env=_env()) == 2
    assert "commit" in capsys.readouterr().out


def test_resume_rejects_conflicting_options(tmp_path, capsys):
    assert cli.main(["run", "--resume", str(tmp_path), "--label", "x"], llm_factory=boom_factory,
                    env=_env()) == 2


def test_llm_unavailable_stops_run_cleanly(monkeypatch, tmp_path):
    from bot.replay.llm import LLMUnavailable

    class Down:
        async def chat(self, *a):
            raise LLMUnavailable("NanoGPT tidak bisa dihubungi")
    run_dir = _run(monkeypatch, tmp_path, "mati", Down(), names=("w1", "w2"))
    meta = json.loads((run_dir / "meta.json").read_text())
    assert [w["name"] for w in meta["windows"]] == ["w1"]
    assert meta["windows"][0]["stopped"] == "llm_unavailable"


def _db_with_fee(tmp_path, fee):
    from bot import env_settings
    from bot.db import Base, make_engine, make_session_factory
    url = f"sqlite:///{tmp_path}/bot.db"
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        env_settings.save(s, {"taker_fee_pct": fee})
    return url


def test_run_uses_fees_from_the_bot_database_and_resume_keeps_them(monkeypatch, tmp_path):
    url = _db_with_fee(tmp_path, 0.08)
    _setup(monkeypatch, ("w1", "w2"))
    monkeypatch.setattr(cli, "get_env", lambda: env(database_url=url))
    seen, real = [], cli.run_window

    async def spy(*a, **k):
        seen.append(a[-1].taker_fee_pct)
        return await real(*a, **k)
    monkeypatch.setattr(cli, "run_window", spy)
    assert cli.main(_args(tmp_path, "--yes", "--max-calls", "1"), llm_factory=lambda e: ScriptedLLM()) == 0
    run_dir = next((tmp_path / "out").iterdir())
    assert json.loads((run_dir / "meta.json").read_text())["env"]["taker_fee_pct"] == 0.08
    _db_with_fee(tmp_path, 0.01)  # Setting diubah di tengah jalan
    assert cli.main(["run", "--resume", str(run_dir), "--yes", "--data-dir", str(tmp_path / "bin")],
                    llm_factory=lambda e: ScriptedLLM()) == 0
    assert set(seen) == {0.08} and len(seen) >= 3


def test_run_stops_when_the_bot_database_is_unreadable(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch)
    monkeypatch.setattr(cli, "get_env", lambda: env(database_url=f"sqlite:///{tmp_path}/kosong.db"))
    assert cli.main(_args(tmp_path, "--yes"), llm_factory=boom_factory) == 2
    assert "tidak bisa dibaca" in capsys.readouterr().out
