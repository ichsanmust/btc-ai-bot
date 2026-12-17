"""Uji ulang prompt AI yang tersimpan: format lama vs format baru (docs/efisiensi-llm.md).

Setiap keputusan di `ai_decisions` dikirim ulang ke LLM: prompt lama apa adanya 2x (mengukur variasi
alami LLM) dan prompt yang sama ditulis ulang dengan format baru (`bot.ai.prompts`) 1x. System prompt
asli dipakai di semua varian, jadi yang diuji hanya format data. Hanya membaca database, tidak menulis.

    .venv/bin/python -m scripts.llm_format_check --out data/llm_format_check/run1.json
    .venv/bin/python -m scripts.llm_format_check --report data/llm_format_check/run1.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from bot.ai.llm import LLMClient, LLMError
from bot.ai.prompts import _dump, _prompt_context
from bot.ai.schemas import EntryDecision, ManageDecision, parse_json_object
from bot.config import get_env
from bot.db import make_engine, make_session_factory
from bot.ai.agents import TREND_FILTER_MODEL
from bot.models import AIDecision
from bot.settings_store import load_settings

VARIANTS = ("old_a", "old_b", "new")
_HEADS = ("\n\nMode: ", "\n\nPemicu: ")


def split_prompt(stored: str) -> tuple[str, str]:
    """Stored prompt is f"{system}\\n\\n{user}"; user starts with 'Mode:' (entry) or 'Pemicu:' (manage)."""
    i = max(stored.rfind(h) for h in _HEADS)
    if i < 0:
        raise ValueError("prompt tanpa baris Mode:/Pemicu:")
    return stored[:i], stored[i + 2:]


def to_new_format(user: str) -> str:
    out = []
    for line in user.split("\n"):
        if line.startswith("Konteks pasar: "):
            line = "Konteks pasar: " + _dump(_prompt_context(json.loads(line[len("Konteks pasar: "):])))
        out.append(line)
    return "\n".join(out)


def _atr(user: str) -> float | None:
    for line in user.split("\n"):
        if line.startswith("Status bot: "):
            return (json.loads(line[len("Status bot: "):]).get("risk_rules") or {}).get("atr14_1h")
    return None


async def _ask(llm: LLMClient, model: str, system: str, user: str, schema, sem: asyncio.Semaphore) -> dict:
    async with sem:
        for _ in range(2):  # same as the bot: one retry
            try:
                res = await llm.chat(model, system, user)
            except LLMError as e:
                err = str(e)
                continue
            try:
                d = schema.model_validate(parse_json_object(res.text)).model_dump()
            except ValueError as e:
                err = f"parse: {e}"[:200]
                continue
            return {"decision": d, "prompt_tokens": res.prompt_tokens, "completion_tokens": res.completion_tokens}
        return {"error": err}


def replayable(row) -> bool:
    """Only real LLM answers: skip failed calls and the code trend filter's NO_TRADE rows."""
    return row.status != "FAILED" and row.model != TREND_FILTER_MODEL


async def run(out: Path, limit: int | None, concurrency: int) -> None:
    env = get_env()
    sf = make_session_factory(make_engine(env.database_url))
    with sf() as s:
        model = load_settings(s).llm_model or env.llm_model
        rows = s.execute(select(AIDecision).order_by(AIDecision.id)).scalars().all()
        rows = [(r.id, r.role, r.action, r.prompt) for r in rows if replayable(r)]
    if limit:
        rows = rows[:limit]
    llm = LLMClient(env.llm_base_url, env.nanogpt_api_key)
    sem = asyncio.Semaphore(concurrency)

    async def one(did, role, action, stored):
        system, user_old = split_prompt(stored)
        user_new = to_new_format(user_old)
        schema = ManageDecision if role == "MANAGE" else EntryDecision
        prompts = {"old_a": user_old, "old_b": user_old, "new": user_new}
        res = await asyncio.gather(*(_ask(llm, model, system, prompts[v], schema, sem) for v in VARIANTS))
        print(f"#{did} {role} live={action} -> " + " ".join(
            f"{v}={r.get('decision', {}).get('action', 'ERR')}" for v, r in zip(VARIANTS, res)), flush=True)
        return {"id": did, "role": role, "live_action": action, "atr": _atr(user_old),
                "chars": {"old": len(system) + len(user_old), "new": len(system) + len(user_new)},
                **dict(zip(VARIANTS, res))}

    results = await asyncio.gather(*(one(*r) for r in rows))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": model, "results": results}, ensure_ascii=False, indent=1))
    print(f"\nTersimpan: {out}\n")
    report(out)


_LEVELS = {"ENTRY": ("entry", "stop_loss", "take_profit"), "MANAGE": ("new_stop_loss",)}


def _pair(results: list[dict], a: str, b: str) -> dict:
    n = same = 0
    diffs = []
    for r in results:
        da, db = r[a].get("decision"), r[b].get("decision")
        if da is None or db is None:
            continue
        n += 1
        if da["action"] != db["action"]:
            continue
        same += 1
        atr = r.get("atr")
        for k in _LEVELS["MANAGE" if r["role"] == "MANAGE" else "ENTRY"]:
            if atr and da.get(k) is not None and db.get(k) is not None:
                diffs.append(abs(da[k] - db[k]) / atr)
    return {"n": n, "same": same, "pct": round(100 * same / n, 1) if n else None,
            "avg_level_diff_atr": round(sum(diffs) / len(diffs), 3) if diffs else None}


def report(path: Path) -> None:
    data = json.loads(path.read_text())
    res = data["results"]
    print(f"Model: {data['model']} · keputusan: {len(res)}")
    for a, b in (("old_a", "old_b"), ("old_a", "new"), ("old_b", "new")):
        p = _pair(res, a, b)
        print(f"  {a} vs {b}: aksi sama {p['same']}/{p['n']} ({p['pct']}%), "
              f"selisih level rata-rata {p['avg_level_diff_atr']} ATR")
    errs = {v: sum(1 for r in res if "error" in r[v]) for v in VARIANTS}
    print(f"  gagal jawab: {errs}")
    tok = {v: [r[v]["prompt_tokens"] for r in res if r[v].get("prompt_tokens")] for v in VARIANTS}
    old = tok["old_a"] + tok["old_b"]
    if old and tok["new"]:
        o, n = sum(old) / len(old), sum(tok["new"]) / len(tok["new"])
        print(f"  token input rata-rata: lama {o:.0f}, baru {n:.0f} ({100 * (1 - n / o):.1f}% lebih hemat)")
    ch = [(r["chars"]["old"], r["chars"]["new"]) for r in res]
    print(f"  karakter rata-rata: lama {sum(c[0] for c in ch) / len(ch):.0f}, baru {sum(c[1] for c in ch) / len(ch):.0f}")
    print("  beda aksi (lama A / lama B / baru):")
    for r in res:
        acts = [r[v].get("decision", {}).get("action", "ERR") for v in VARIANTS]
        if len(set(acts)) > 1:
            print(f"    #{r['id']} {r['role']} live={r['live_action']}: {' / '.join(acts)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/llm_format_check/run.json"))
    ap.add_argument("--report", type=Path, help="hanya cetak laporan dari file hasil")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--concurrency", type=int, default=4)
    a = ap.parse_args()
    if a.report:
        report(a.report)
    else:
        asyncio.run(run(a.out, a.limit, a.concurrency))


if __name__ == "__main__":
    main()
