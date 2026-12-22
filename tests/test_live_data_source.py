"""Keputusan pemilik 2026-12-22: data live hanya dari MEXC; Binance hanya untuk backtest dan replay."""
import re
import subprocess
import sys
from pathlib import Path

BOT = Path(__file__).resolve().parent.parent / "bot"
OFFLINE = {"backtest", "replay"}


def test_no_binance_outside_backtest_and_replay():
    hits = [str(f.relative_to(BOT)) for f in BOT.rglob("*")
            if f.suffix in {".py", ".js", ".html"} and f.relative_to(BOT).parts[0] not in OFFLINE
            and "vendor" not in f.parts and re.search("binance", f.read_text(), re.I)]
    assert hits == []


def test_live_bot_does_not_load_offline_modules():
    code = "import sys, bot.__main__; print([m for m in sys.modules if m.startswith(('bot.backtest', 'bot.replay'))])"
    out = subprocess.run([sys.executable, "-c", code], cwd=BOT.parent, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
