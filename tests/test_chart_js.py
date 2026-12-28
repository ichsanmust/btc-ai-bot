"""Penanda chart mengikuti skala harga (onScaleInput di chart.js), dijalankan dengan node; dilewati bila node tidak ada."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CHART = Path(__file__).resolve().parent.parent / "bot/web/static/chart.js"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node tidak terpasang")
def test_dots_and_setup_box_follow_the_price_scale_without_zones():
    fn = re.search(r"^  const onScaleInput = .*?^  };", CHART.read_text(), re.M | re.S).group()
    code = f"""const run = (dotNodes, rawSetup, rawZones, ev) => {{ let n = 0; const scheduleDots = () => {{ n += 1; }};
      {fn}
      onScaleInput(ev); return n; }};
      const touch = {{ type: "touchmove" }};
      console.log(JSON.stringify([run([1], null, [], touch), run([], {{}}, [], touch), run([], null, [1], touch), run([], null, [], touch),
        run([1], null, [], {{ type: "pointermove", buttons: 1 }}), run([1], null, [], {{ type: "pointermove", buttons: 0 }})]));"""
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [1, 1, 1, 0, 1, 0]   # lewat tanpa menekan tidak menggambar ulang
