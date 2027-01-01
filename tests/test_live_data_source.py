"""Keputusan pemilik 2026-12-22: data live hanya dari MEXC; Binance hanya untuk backtest dan replay. Pengecualian sejak
2027-01-01: delta (CVD) untuk AI Perencana, karena candle MEXC tidak memisahkan beli dan jual."""
import re
import subprocess
import sys
from pathlib import Path

BOT = Path(__file__).resolve().parent.parent / "bot"
OFFLINE = {"backtest", "replay"}
DELTA = {"market/flow.py"}  # satu-satunya yang meminta data
MENTIONS = {"__main__.py", "config.py", "env_settings.py", "rules.py", "engine/runner.py", "engine/breakout.py",
            "web/static/setting-fields.js"}  # alamatnya di Setting, pemasangannya, dan penjelasan


def test_live_binance_is_the_delta_only():
    hits = {str(f.relative_to(BOT)) for f in BOT.rglob("*")
            if f.suffix in {".py", ".js", ".html"} and f.relative_to(BOT).parts[0] not in OFFLINE
            and "vendor" not in f.parts and re.search("binance", f.read_text(), re.I)}
    assert hits <= DELTA | MENTIONS, hits - DELTA - MENTIONS
    assert [f for f in hits if "/api/v3/" in (BOT / f).read_text()] == [*DELTA]


def test_live_bot_does_not_load_offline_modules():
    code = "import sys, bot.__main__; print([m for m in sys.modules if m.startswith(('bot.backtest', 'bot.replay'))])"
    out = subprocess.run([sys.executable, "-c", code], cwd=BOT.parent, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
