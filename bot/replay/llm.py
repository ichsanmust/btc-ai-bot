"""Pembungkus LLM untuk replay: penghitung + batas, cache jawaban (pause/lanjut), dan retry jaringan."""
from __future__ import annotations

import asyncio
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from bot.ai.llm import LLMError, LLMResult


class ReplayStop(Exception):
    """Menghentikan replay dengan rapi. Sengaja bukan LLMError agar tidak ditangkap _Agent._call."""
    reason = "stopped"


class CallLimitReached(ReplayStop):
    """Batas `--max-calls` tercapai."""
    reason = "max_calls"


class LLMUnavailable(ReplayStop):
    """LLM tetap gagal setelah semua retry (jaringan putus, kuota habis). Lanjutkan nanti dengan --resume."""
    reason = "llm_unavailable"


class CountingLLM:
    def __init__(self, inner, max_calls: int | None):
        self.inner = inner
        self.max_calls = max_calls
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    async def chat(self, model: str, system: str, user: str) -> LLMResult:
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise CallLimitReached(f"batas {self.max_calls} panggilan LLM tercapai")
        result = await self.inner.chat(model, system, user)
        self.calls += 1
        self.prompt_tokens += result.prompt_tokens or 0
        self.completion_tokens += result.completion_tokens or 0
        return result


def _key(model: str, system: str, user: str) -> str:
    h = hashlib.sha256()
    for part in (model, system, user):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


class CachingLLM:
    """Menyimpan setiap jawaban ke file JSONL (satu baris, langsung di-flush). Saat replay diulang dengan
    --resume, prompt yang sama ke-n kali mendapat jawaban ke-n yang tersimpan tanpa memanggil LLM, sehingga
    jalannya replay identik sampai titik berhenti, lalu lanjut memanggil LLM asli."""

    def __init__(self, inner, path: Path):
        self.inner = inner
        self.path = Path(path)
        self.hits = 0
        self._cache: dict[str, list[dict]] = defaultdict(list)
        self._seen: dict[str, int] = defaultdict(int)
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    self._cache[row["k"]].append(row)
                except (ValueError, KeyError, TypeError):
                    continue  # baris terakhir terpotong saat proses dimatikan
        self._file = None

    async def chat(self, model: str, system: str, user: str) -> LLMResult:
        k = _key(model, system, user)
        n = self._seen[k]
        self._seen[k] = n + 1
        rows = self._cache[k]
        if n < len(rows):
            self.hits += 1
            r = rows[n]
            return LLMResult(r["text"], r.get("pt"), r.get("ct"), 0)
        result = await self.inner.chat(model, system, user)
        row = {"k": k, "text": result.text, "pt": result.prompt_tokens, "ct": result.completion_tokens}
        rows.append(row)
        if self._file is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = self.path.open("a", encoding="utf-8")
            if self.path.stat().st_size and not self.path.read_bytes().endswith(b"\n"):
                self._file.write("\n")  # pisahkan dari baris terpotong
        self._file.write(json.dumps(row, ensure_ascii=False) + "\n")
        self._file.flush()
        return result


DEFAULT_DELAYS = (5, 15, 30, 60, 120, 120, 120, 120, 120, 120)  # ±14 menit sebelum menyerah


class RetryingLLM:
    """Mengulang panggilan yang gagal (jaringan putus setelah laptop tidur, 429, 5xx). Setelah semua jeda
    habis, lempar LLMUnavailable agar replay berhenti rapi dan bisa dilanjutkan dengan --resume, bukan
    mencatat keputusan FAILED yang merusak hasil."""

    def __init__(self, inner, delays=DEFAULT_DELAYS, sleep=asyncio.sleep, log=print):
        self.inner = inner
        self.delays = tuple(delays)
        self.sleep = sleep
        self.log = log

    async def chat(self, model: str, system: str, user: str) -> LLMResult:
        for attempt in range(len(self.delays) + 1):
            try:
                return await self.inner.chat(model, system, user)
            except LLMError as e:
                if attempt == len(self.delays):
                    raise LLMUnavailable(f"LLM gagal {attempt + 1} kali: {e}") from None
                wait = self.delays[attempt]
                self.log(f"LLM gagal ({e}); coba lagi dalam {wait} detik")
                await self.sleep(wait)
        raise AssertionError("tidak tercapai")


def estimate(hours: int, trend_entry: bool = True) -> dict:
    # tanpa entry tren per jam, AI hanya dipanggil saat ada lonjakan dan selama posisinya terbuka
    calls = round(hours * (1.15 if trend_entry else 0.2))
    return {"calls": calls, "tokens": calls * 8000}
