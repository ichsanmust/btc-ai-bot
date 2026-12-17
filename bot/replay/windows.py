"""Jendela replay: 14 hari, dipilih berdasarkan rezim dominan lalu dibekukan di windows.json."""
from __future__ import annotations

import bisect
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

WINDOWS_JSON = Path(__file__).with_name("windows.json")
WINDOW_DAYS = 14
WINDOW_SECONDS = WINDOW_DAYS * 86400
TAIL_SECONDS = 74 * 3600  # sama dengan data.TAIL_SECONDS: jendela + sisa simulasi harus ada datanya

# urutan pemilihan: label -> (nama, rezim yang dihitung)
_LABELS = [
    ("naik", ("TREND_UP",)),
    ("turun", ("TREND_DOWN",)),
    ("sideways", ("RANGE", "SEPI")),
    ("volatil", ("SHOCK", "SQUEEZE")),
]


@dataclass(frozen=True)
class Window:
    name: str
    regime: str
    start: int

    @property
    def end(self) -> int:
        return self.start + WINDOW_SECONDS


def load_windows(path: Path = WINDOWS_JSON) -> list[Window]:
    rows = json.loads(Path(path).read_text())
    return [Window(r["name"], r["regime"], r["start"]) for r in rows]


def pick_windows(regime_series: list[dict], years: tuple[int, int]) -> list[Window]:
    """Pilih satu jendela per label (skor tertinggi, tidak tumpang tindih). Kandidat: Senin 00:00 UTC."""
    ts = [r["ts"] for r in regime_series]
    regimes = [r["regime"] for r in regime_series]
    first = int(datetime(years[0], 1, 1, tzinfo=timezone.utc).timestamp())
    last = int(datetime(years[1] + 1, 1, 1, tzinfo=timezone.utc).timestamp())
    last = min(last, ts[-1] - TAIL_SECONDS) - WINDOW_SECONDS  # start terakhir yang masih punya data
    monday = first + ((7 - datetime.fromtimestamp(first, timezone.utc).weekday()) % 7) * 86400
    candidates = list(range(monday, last + 1, 7 * 86400))

    def score(start: int, wanted: tuple[str, ...]) -> float:
        i, j = bisect.bisect_left(ts, start), bisect.bisect_left(ts, start + WINDOW_SECONDS)
        return sum(1 for r in regimes[i:j] if r in wanted) / (j - i) if j > i else 0.0

    picked: list[Window] = []
    for label, wanted in _LABELS:
        best: tuple[float, int] | None = None
        for s in candidates:
            if any(s < w.start + WINDOW_SECONDS and w.start < s + WINDOW_SECONDS for w in picked):
                continue
            sc = score(s, wanted)
            if best is None or sc > best[0]:
                best = (sc, s)
        if best is not None:
            picked.append(Window(f"{label}-1", wanted[0] if len(wanted) == 1 else "+".join(wanted), best[1]))
    return picked
