"""Jalankan semua test dengan beberapa proses sekaligus, sekitar 5 kali lebih cepat dari `pytest` biasa.

    .venv/bin/python scripts/test.py              # semua file test
    .venv/bin/python scripts/test.py -k trailing  # argumen lain diteruskan ke pytest

Tiap file test dijalankan di prosesnya sendiri; file yang paling lama didahulukan. Yang gagal ditampilkan utuh, dan
keluarannya bukan 0 bila ada yang gagal."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NO_TESTS = 5  # kode keluar pytest: tidak ada test yang cocok (misalnya dengan -k)
SLOW = ("test_rules", "test_web", "test_runner", "test_replay_driver")  # didahulukan
TIMEOUT_S = 600


def workers() -> int:
    """Sisakan satu inti untuk pekerjaan lain."""
    return max(2, min(6, (os.cpu_count() or 2) - 1))


def ordered(files: list[Path]) -> list[Path]:
    return sorted(files, key=lambda f: (SLOW.index(f.stem) if f.stem in SLOW else len(SLOW), -f.stat().st_size, f.name))


def run(file: Path, args: list[str]) -> tuple[Path, int, str, float]:
    start = time.monotonic()
    try:
        done = subprocess.run([sys.executable, "-m", "pytest", "-q", str(file), *args], cwd=ROOT, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=TIMEOUT_S)
        code, out = done.returncode, done.stdout
    except subprocess.TimeoutExpired as e:
        code, out = 1, f"{file.name}: tidak selesai dalam {TIMEOUT_S} detik\n{e.stdout or ''}"
    return file, code, out, time.monotonic() - start


def main(args: list[str]) -> int:
    start = time.monotonic()
    files = ordered(list((ROOT / "tests").glob("test_*.py")))
    passed, failed, slowest = 0, [], []
    with ThreadPoolExecutor(workers()) as pool:
        for done in as_completed([pool.submit(run, f, args) for f in files]):
            file, code, out, seconds = done.result()
            passed += sum(int(n) for n in re.findall(r"(\d+) passed", out.splitlines()[-1] if out.splitlines() else ""))
            slowest.append((seconds, file.name))
            if code not in (0, NO_TESTS):
                failed.append(file.name)
                print(out, flush=True)
    slowest.sort(reverse=True)
    print(f"{passed} test lolos di {len(files)} file, {time.monotonic() - start:.0f} detik "
          f"({workers()} proses; terlama {', '.join(f'{n} {s:.0f} dtk' for s, n in slowest[:3])})")
    if failed:
        print(f"GAGAL: {', '.join(sorted(failed))}")
    return 1 if failed or not passed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
