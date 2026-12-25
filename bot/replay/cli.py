"""CLI replay: `python -m bot.replay windows|run|compare|report`. Biaya simulasi dibaca dari Setting
di database bot; selain itu database live tidak disentuh, dan tidak pernah ditulisi."""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import subprocess
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from bot import env_settings, llm_connections
from bot.config import get_env
from bot.replay.data import DataMissing, Mask, load_series
from bot.replay.driver import run_window
from bot.replay.llm import CachingLLM, CountingLLM, RetryingLLM, estimate
from bot.replay.metrics import combine, window_metrics
from bot.replay.report import render_compare, render_run
from bot.replay.windows import WINDOW_SECONDS, WINDOWS_JSON, load_windows
from bot.settings_store import BotSettings

DEFAULT_DATA_DIR = "data/binance"
DEFAULT_OUT_DIR = "data/replay"
WINDOW_HOURS = 14 * 24
ENV_KEYS = ("taker_fee_pct", "maker_fee_pct", "slippage_pct", "liq_buffer_pct", "mmr_fallback")


def _date(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def _git(*args: str) -> str | None:
    try:
        r = subprocess.run(["git", *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _cmd_windows(_args, _env, _factory) -> int:
    skor = {r["name"]: r.get("skor") for r in json.loads(WINDOWS_JSON.read_text())}
    for w in load_windows():
        print(f"{w.name}\t{w.regime}\t{_date(w.start)} s.d. {_date(w.end)}\tskor {skor.get(w.name, '—')}")
    return 0


def _metrics_for(meta: dict, run_dir: Path, data_dir: Path, loaded: dict | None = None):
    """Hitung ulang metrik tiap jendela dari database + series tersamar; urut kronologis."""
    items = []
    for w in meta["windows"]:
        mask = Mask(w["mask"]["time_shift"], w["mask"]["price_factor"])
        real_start = w["start"] - mask.time_shift
        series = (loaded or {}).get(w["name"])
        if series is None:
            series = load_series(data_dir, real_start, real_start + WINDOW_SECONDS, mask)
        m = window_metrics(run_dir / w["db"], series, mask, end_ts=w["ended_ts"])
        items.append((w["start"], w["name"], m))
    items.sort(key=lambda x: x[0])
    per = {name: m for _, name, m in items}
    return per, combine(list(per.values()))


def _write_report(meta: dict, run_dir: Path, data_dir: Path, loaded: dict | None = None) -> Path:
    per, total = _metrics_for(meta, run_dir, data_dir, loaded)
    path = run_dir / "report.html"
    path.write_text(render_run(meta, per, total), encoding="utf-8")
    return path


RESUME_CONFLICTS = ("label", "connection", "model", "settings", "seed", "windows")
CACHE_FILE = "llm_cache.jsonl"


def _resume_state(args):
    """Baca meta.json run lama untuk --resume. Kembalikan dict atau kode keluar (int) bila tidak bisa."""
    bad = [f"--{k}" for k in RESUME_CONFLICTS if getattr(args, k) is not None] + (["--no-mask"] if args.no_mask else [])
    if bad:
        print(f"--resume memakai setelan run lama; jangan pakai {', '.join(bad)}.")
        return 2
    run_dir = Path(args.resume)
    meta = _load_meta(run_dir)
    if meta is None:
        return 2
    if "requested_windows" not in meta:
        print("Run ini dibuat sebelum fitur --resume ada, jadi tidak bisa dilanjutkan.")
        return 2
    head = _git("rev-parse", "HEAD") or "?"
    if meta["commit"] != head:
        print(f"Run dibuat di commit {meta['commit'][:7]}, sekarang {head[:7]}. "
              f"Checkout commit yang sama dulu agar prompt identik.")
        return 2
    return {"run_dir": run_dir, "meta": meta}


def _cmd_run(args, env, factory) -> int:
    all_windows = {w.name: w for w in load_windows()}
    resume = None
    if args.resume:
        resume = _resume_state(args)
        if isinstance(resume, int):
            return resume
        old = resume["meta"]
        names, model, settings, seed = old["requested_windows"], old["model"], old["settings"], old["seed"]
        masked, label = old["masked"], old["label"]
        # biaya run lama, supaya semua jendela dihitung sama walau Setting sudah berubah
        env = env.model_copy(update={k: v for k, v in (old.get("env") or {}).items() if k in ENV_KEYS and v is not None})
    else:
        if not args.label:
            print("--label wajib diisi (kecuali dengan --resume).")
            return 2
        label, masked = args.label, not args.no_mask
        names = [n for n in args.windows.split(",") if n] if args.windows else list(all_windows)
    unknown = [n for n in names if n not in all_windows]
    if unknown:
        print(f"Jendela tidak dikenal: {', '.join(unknown)}. Lihat `python -m bot.replay windows`.")
        return 2
    connection = resume["meta"].get("connection") if resume else args.connection
    setup = client = conn_model = None
    if factory is None:  # koneksi dari database bot; belum ada panggilan LLM di sini
        try:
            conn, client = llm_connections.open_from_db(env.database_url, connection)
        except llm_connections.NotReady as e:
            print(f"Koneksi LLM: {e}.")
            return 2
        except SQLAlchemyError as e:
            print(f"Koneksi LLM di database bot tidak bisa dibaca ({type(e).__name__}). Pastikan MySQL jalan.")
            return 2
        connection, conn_model = conn.name, conn.model
        setup = {"kind": conn.kind, "base_url": conn.base_url, "thinking": conn.thinking}
        if resume:  # run sebelum fitur koneksi: tanpa setelan thinking
            was = old.get("connection_setup") or {"thinking": "auto"}
            if ("connection" not in old and conn_model != model) or any(setup[k] != v for k, v in was.items()):
                print(f"Setelan koneksi {connection} berbeda dari run lama (model {model}, "
                      + ", ".join(f"{k} {v}" for k, v in was.items()) + "); samakan dulu di Setting.")
                return 2
    if resume is None:
        model = args.model or conn_model
        if not model:
            print("Model LLM kosong: pakai --model.")
            return 2
        settings = asdict(BotSettings())
        if args.settings:
            try:
                override = json.loads(Path(args.settings).read_text())
            except (OSError, ValueError) as e:
                print(f"Gagal membaca --settings {args.settings}: {e}")
                return 2
            if not isinstance(override, dict):
                print(f"--settings {args.settings} harus berisi objek JSON.")
                return 2
            bad = sorted(set(override) - set(settings))
            if bad:
                print(f"Kunci --settings tidak dikenal: {', '.join(bad)}. Kunci yang sah ada di BotSettings.")
                return 2
            settings.update(override)
        settings["llm_model"] = model
        seed = args.seed if args.seed is not None else random.randrange(2**31)
    data_dir = Path(args.data_dir)

    # Jendela yang sudah selesai di run lama dipertahankan; sisanya diulang (cache membuatnya cepat).
    done = [w for w in resume["meta"]["windows"] if w["stopped"] is None] if resume else []
    done_names = {w["name"] for w in done}

    # Validasi data semua jendela dulu, sebelum LLM dibuat atau dipanggil.
    plan = []
    for name in names:
        if name in done_names:
            continue
        w = all_windows[name]
        mask = Mask.random(seed, w.start) if masked else Mask.none()
        try:
            series = load_series(data_dir, w.start, w.end, mask)
        except DataMissing as e:
            print(f"Data tidak lengkap untuk jendela {name}: {e}\nData diharapkan di {data_dir}.")
            return 2
        plan.append((w, mask, series))

    est = estimate(WINDOW_HOURS * len(plan))
    print(f"Perkiraan: {est['calls']} panggilan LLM, ±{est['tokens']} token untuk {len(plan)} jendela"
          + (" (jawaban yang tersimpan tidak dihitung ulang)." if resume else "."))
    if not args.yes:
        if input("Lanjut? [y/N] ").strip().lower() not in ("y", "ya", "yes"):
            print("Dibatalkan.")
            return 1

    if resume:
        run_dir, run_id = resume["run_dir"], resume["meta"]["run_id"]
        prior_s, resumed = resume["meta"].get("duration_s", 0), resume["meta"].get("resumed", 0) + 1
        for w, _m, _s in plan:  # database jendela yang belum selesai dibuat ulang dari awal
            for suffix in ("", "-wal", "-shm"):
                (run_dir / f"{w.name}.db{suffix}").unlink(missing_ok=True)
    else:
        run_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{re.sub(r'[^A-Za-z0-9_-]+', '-', label)}"
        run_dir = Path(args.out_dir) / run_id
        prior_s, resumed = 0, 0
    run_dir.mkdir(parents=True, exist_ok=True)
    cache = CachingLLM(RetryingLLM(client or factory(env)), run_dir / CACHE_FILE)
    llm = CountingLLM(cache, args.max_calls)
    t0 = time.time()
    wins_meta, loaded = list(done), {}
    trading_env = {k: getattr(env, k, None) for k in ENV_KEYS}
    print("Biaya simulasi: " + ", ".join(f"{k}={v}" for k, v in trading_env.items()))

    def write_meta() -> dict:
        meta = {"label": label, "run_id": run_id, "commit": _git("rev-parse", "HEAD") or "?",
                "dirty": bool(_git("status", "--porcelain")), "model": model, "settings": settings,
                "connection": connection, "connection_setup": setup,
                "env": trading_env, "windows": wins_meta, "duration_s": round(prior_s + time.time() - t0, 1),
                "seed": seed, "masked": masked, "requested_windows": names, "resumed": resumed}
        (run_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        return meta

    write_meta()  # sejak awal, agar run yang dimatikan paksa tetap bisa dilanjutkan
    completed = False
    try:
        for w, mask, series in plan:
            db_name = f"{w.name}.db"
            before = (llm.calls, llm.prompt_tokens, llm.completion_tokens)  # budget global, hitungan per jendela
            res = asyncio.run(run_window(w, series, mask, llm, settings, run_dir / db_name, env))
            loaded[w.name] = series
            wins_meta.append({
                "name": w.name, "regime": w.regime, "start_real": _date(w.start),
                "start": w.start + mask.time_shift,
                "mask": {"time_shift": mask.time_shift, "price_factor": mask.price_factor},
                "calls": llm.calls - before[0], "prompt_tokens": llm.prompt_tokens - before[1],
                "completion_tokens": llm.completion_tokens - before[2],
                "stopped": res.stopped, "open_at_stop": sum(res.open_at_stop.values()),
                "ended_ts": res.ended_ts, "db": db_name})
            write_meta()
            if res.stopped == "max_calls":
                print(f"Berhenti di jendela {w.name}: batas panggilan tercapai; jendela berikutnya tidak dijalankan.")
                break
            if res.stopped == "llm_unavailable":
                print(f"Berhenti di jendela {w.name}: LLM tidak bisa dihubungi. Lanjutkan nanti dengan:\n"
                      f"  python -m bot.replay run --resume {run_dir} --yes")
                break
        completed = True
    finally:
        meta = write_meta()
        if cache.hits:
            print(f"Jawaban dari cache: {cache.hits}")
        if not completed:
            print(f"Replay terputus. Lanjutkan dengan: python -m bot.replay run --resume {run_dir} --yes")
            if wins_meta:  # laporan sebagian, upaya terbaik
                try:
                    _write_report(meta, run_dir, data_dir, loaded)
                except Exception as e:  # noqa: BLE001
                    print(f"Laporan sebagian gagal dibuat: {e}")
    print(f"Laporan: {_write_report(meta, run_dir, data_dir, loaded)}")
    return 0


def _load_meta(run_dir: Path) -> dict | None:
    p = run_dir / "meta.json"
    if not p.exists():
        print(f"meta.json tidak ada di {run_dir}")
        return None
    return json.loads(p.read_text())


def _cmd_report(args, _env, _factory) -> int:
    run_dir = Path(args.run_dir)
    meta = _load_meta(run_dir)
    if meta is None:
        return 2
    try:
        print(f"Laporan: {_write_report(meta, run_dir, Path(args.data_dir))}")
    except DataMissing as e:
        print(f"Data tidak lengkap: {e}")
        return 2
    return 0


def _cmd_compare(args, _env, _factory) -> int:
    dir_a, dir_b = Path(args.run_dir_a), Path(args.run_dir_b)
    metas = [_load_meta(d) for d in (dir_a, dir_b)]
    if None in metas:
        return 2
    try:
        (per_a, tot_a), (per_b, tot_b) = (_metrics_for(m, d, Path(args.data_dir))
                                          for m, d in zip(metas, (dir_a, dir_b)))
    except DataMissing as e:
        print(f"Data tidak lengkap: {e}")
        return 2
    out = Path(args.out_dir) / f"compare-{dir_a.name}-vs-{dir_b.name}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_compare(metas[0], tot_a, per_a, metas[1], tot_b, per_b), encoding="utf-8")
    print(f"Perbandingan: {out}")
    return 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m bot.replay", description="Replay historis bot BTC.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("windows", help="daftar jendela replay").set_defaults(fn=_cmd_windows)

    r = sub.add_parser("run", help="jalankan percobaan")
    r.add_argument("--windows", help="nama jendela dipisah koma (default: semua)")
    r.add_argument("--label")
    r.add_argument("--resume", metavar="RUN_DIR", help="lanjutkan run yang terputus (pakai setelan run lama)")
    r.add_argument("--connection", metavar="NAMA", help="koneksi LLM dari Setting (default: yang aktif)")
    r.add_argument("--model")
    r.add_argument("--settings", help="file JSON penimpa setting")
    r.add_argument("--no-mask", action="store_true")
    r.add_argument("--seed", type=int)
    r.add_argument("--max-calls", type=int)
    r.add_argument("--yes", action="store_true")
    r.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    r.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    r.set_defaults(fn=_cmd_run)

    c = sub.add_parser("compare", help="bandingkan dua percobaan")
    c.add_argument("run_dir_a")
    c.add_argument("run_dir_b")
    c.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    c.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    c.set_defaults(fn=_cmd_compare)

    rp = sub.add_parser("report", help="buat ulang report.html tanpa LLM")
    rp.add_argument("run_dir")
    rp.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    rp.set_defaults(fn=_cmd_report)
    return p


def main(argv: list[str] | None = None, *, llm_factory=None, env=None) -> int:
    args = _parser().parse_args(argv)
    if env is None:
        env = get_env()
        if args.cmd == "run" and not args.resume:
            try:
                env = env_settings.with_trading_from_db(env)
            except SQLAlchemyError as e:
                print(f"Setting di database bot tidak bisa dibaca ({type(e).__name__}). Pastikan MySQL jalan.")
                return 2
    return args.fn(args, env, llm_factory)
