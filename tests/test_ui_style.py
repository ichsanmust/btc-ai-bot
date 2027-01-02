import re
from pathlib import Path

from bot.rules import RULES

STATIC = Path("bot/web/static")
TOKENS = {"--bg": "#000000", "--card": "#131312", "--surface": "#1e1e1c", "--line": "#33322e", "--text": "#eeece6",
          "--muted": "#969187", "--up": "#1fd17f", "--down": "#ff5a4f", "--accent": "#f7931a"}


def _root_block(css: str) -> str:
    m = re.search(r":root\s*\{(.*?)\}", css, re.S)
    assert m, ":root block not found"
    return m.group(1)


def test_css_tokens():
    root = _root_block((STATIC / "app.css").read_text())
    for name, value in TOKENS.items():
        assert re.search(rf"{re.escape(name)}\s*:\s*{value}\s*;", root), f"{name}: {value}"


def test_css_no_slop():
    css = (STATIC / "app.css").read_text().lower()
    for bad in ("gradient", "box-shadow", "text-shadow", "backdrop-filter", "@import", "http"):
        assert bad not in css, bad


def test_js_hex_only_in_shell():
    # Hanya string yang seluruhnya warna ("#fff", '#f7931a') atau rgb()/rgba(); selector seperti "#tf" tidak cocok.
    pattern = re.compile(r"""(["'`])#[0-9a-fA-F]{3,8}\1|rgba?\(""")
    for path in STATIC.rglob("*.js"):
        if "vendor" in path.relative_to(STATIC).parts or path.name == "shell.js":
            continue
        assert not pattern.search(path.read_text()), f"warna di {path}"


def test_viewport_fit_cover():
    pages = list(STATIC.glob("*.html"))
    assert pages
    for path in pages:
        assert "viewport-fit=cover" in path.read_text(), path.name


def test_focus_ring_2px():
    css = (STATIC / "app.css").read_text()
    m = re.search(r":focus-visible\s*\{([^}]*)\}", css)
    assert m and "2px" in m.group(1)


def test_no_11px_text():
    assert not re.search(r"font-size:\s*11px", (STATIC / "app.css").read_text())


def test_accent_hover_token():
    assert "--accent-hover: #ffa63d" in _root_block((STATIC / "app.css").read_text())


def test_palette_matches_css():
    root = _root_block((STATIC / "app.css").read_text())
    shell = (STATIC / "shell.js").read_text()
    block = re.search(r"PALETTE\s*=\s*\{(.*?)\};", shell, re.S).group(1)
    for key in ("bg", "card", "surface", "line", "text", "muted", "up", "down", "accent", "manage"):
        js = re.search(rf"\b{key}\s*:\s*\"(#[0-9a-fA-F]{{6}})\"", block)
        css = re.search(rf"--{key}\s*:\s*(#[0-9a-fA-F]{{6}})\s*;", root)
        assert js and css, key
        assert js.group(1).lower() == css.group(1).lower(), key


def test_every_page_opens_live_feed():
    """The topbar feed status only leaves "Menyambung…" once the page opens the WebSocket."""
    for path in STATIC.glob("*.js"):
        js = path.read_text()
        if path.name != "shell.js" and "initShell(" in js:
            assert "connectWs(" in js, f"{path.name}: initShell tanpa connectWs, topbar macet di Menyambung…"


def test_every_setting_has_info():
    """Setiap isian di halaman Setting punya penjelasan untuk ikon info."""
    fields = _setting_fields()
    assert len(fields) >= 19
    for key, body in fields.items():
        assert re.search(r'info: "[^"]{20,}"', body), key


def _setting_fields() -> dict[str, str]:
    js = (STATIC / "setting-fields.js").read_text()
    groups = js[js.index("const GROUPS"):js.index("const FIELDS")]
    return {f.split('"')[0]: f for f in re.split(r'\{ key: "', groups)[1:]}


def test_every_setting_rule_has_info():
    """Halaman Proses: aturan dari Setting tanpa teks sendiri memakai teks isian di halaman Setting."""
    fields = _setting_fields()
    for rule in RULES:
        if rule.setting and not rule.info:
            assert rule.setting in fields, rule.id


def test_menu_has_five_tabs_with_proses_second():
    shell = (STATIC / "shell.js").read_text()
    block = shell[shell.index("const TABS"):shell.index("// ---- DOM helper")]
    tabs = re.findall(r'\["(/[a-z]*)", "([^"]+)"', block)
    assert [t[1] for t in tabs] == ["Dashboard", "Proses", "Audit", "Performa", "Setting"]
    assert tabs[1][0] == "/process"


def _luminance(rgb):
    c = [x / 255 / 12.92 if x / 255 <= 0.04045 else ((x / 255 + 0.055) / 1.055) ** 2.4 for x in rgb]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_text_contrast():
    """Teks minimal 4,5:1 di semua latar, termasuk latar berwarna tipis (label untung, rugi, dan nomor posisi)."""
    root = _root_block((STATIC / "app.css").read_text())
    hexes = {k: tuple(int(v[i:i + 2], 16) for i in (0, 2, 4)) for k, v in re.findall(r"--([\w-]+):\s*#([0-9a-f]{6});", root)}
    backgrounds = [hexes[k] for k in ("bg", "card", "surface", "surface-hover")]
    for name in ("text", "text-soft", "muted", "accent", "up", "down-text"):
        for bg in backgrounds:
            assert _contrast(hexes[name], bg) >= 4.5, (name, bg)
    for name, soft in (("accent", "accent-soft"), ("up", "up-soft"), ("down-text", "down-soft")):
        r, g, b, a = map(float, re.search(rf"--{soft}:\s*rgba\(([^)]*)\)", root).group(1).split(","))
        for bg in backgrounds:
            mixed = [f * a + x * (1 - a) for f, x in zip((r, g, b), bg)]
            assert _contrast(hexes[name], mixed) >= 4.5, (soft, bg)
    for fill in ("accent", "accent-hover"):
        assert _contrast(hexes["on-accent"], hexes[fill]) >= 4.5, fill
    assert _contrast((255, 255, 255), hexes["danger"]) >= 4.5


def test_no_template_look():
    """Tanpa label huruf besar semua, untaian titik tengah, atau panah di link."""
    assert "text-transform: uppercase" not in (STATIC / "app.css").read_text()
    for path in [*STATIC.glob("*.js"), *STATIC.glob("*.html")]:
        text = path.read_text()
        for bad in ("·", "&middot;", "&rarr;"):
            assert bad not in text, f"{bad} di {path.name}"


def test_three_is_vendored():
    vendor = STATIC / "vendor"
    assert 'const t="170"' in (vendor / "three.module.min.js").read_text()
    assert "MIT" in (vendor / "three.LICENSE").read_text()


def test_three_is_preloaded_with_the_same_versioned_address():
    """Alamatnya memuat nomor versi karena disimpan lama di browser; alamat yang berbeda membuatnya diunduh dua kali."""
    version = re.search(r'const t="(\d+)"', (STATIC / "vendor" / "three.module.min.js").read_text())[1]
    address = f'"/static/vendor/three.module.min.js?v={version}"'
    for name in ("process-scene.js", "process.js"):
        assert address in (STATIC / name).read_text(), name


def test_three_only_loaded_by_the_scene():
    """Three.js berat: hanya modul ruang kontrol yang memuatnya, dan modul itu dimuat lewat import()."""
    for path in [*STATIC.glob("*.html"), *STATIC.glob("*.js")]:
        if path.name not in ("process-scene.js", "process.js"):
            assert "three.module" not in path.read_text(), path.name
    js = (STATIC / "process.js").read_text()
    assert "await import(" in js
    assert not re.search(r'^import [^\n]*process-scene', js, re.M)
    for name in ("process-scene.js", "process-scene-2d.js"):
        assert f"/static/{name}" in js
        assert "export function createScene(" in (STATIC / name).read_text(), name


def test_js_has_no_cdn():
    for path in STATIC.glob("*.js"):
        urls = re.findall(r"""https?://[^\s"'`)]+""", path.read_text())
        assert not [u for u in urls if re.search(r"cdn|unpkg|jsdelivr|cdnjs", u)], path.name


def test_exit_labels_match_the_bot():
    """Jenis exit ada di bot/exits.py; labels.js harus punya label untuk semuanya."""
    from bot.exits import CLOSE_KINDS
    block = re.search(r"const EXIT = \{(.*?)\};", (STATIC / "labels.js").read_text(), re.S)[1]
    assert re.findall(r"(\w+):", block) == list(CLOSE_KINDS)
    for path in STATIC.glob("*.js"):
        if path.name != "labels.js":
            assert "const CLOSE_KINDS" not in path.read_text(), path.name


def test_dashboard_has_the_account_picker():
    """Dashboard: pilihan akun AI, AI Perencana, dan Lonjakan di atas chart, zona skenario lewat chart.setZones."""
    html = (STATIC / "index.html").read_text()
    picker = html[html.index('id="acct"'):html.index('id="tf"')]
    assert re.findall(r'data-account="(\w+)" aria-pressed=', picker) == ["AI", "AIP", "SPK"]
    js = (STATIC / "dashboard.js").read_text()
    assert '"btcbot.account"' in js and "chart.setZones(" in js
    assert "setZones(zones)" in (STATIC / "chart.js").read_text()


def test_process_page_has_the_same_account_picker():
    """Proses: pilihan akun memakai kunci yang sama dengan Dashboard, dan mengambil data per akun."""
    html = (STATIC / "process.html").read_text()
    picker = html[html.index('id="acct"'):html.index('class="pr-top"')]
    assert re.findall(r'data-account="(\w+)" aria-pressed=', picker) == ["AI", "AIP", "SPK"]
    js = (STATIC / "process.js").read_text()
    assert '"btcbot.account"' in js and "/api/process?account=" in js


def test_pages_preload_exactly_the_scripts_they_import():
    """Impor yang tidak di-preload diunduh berantai; preload yang tidak dipakai mengunduh percuma."""
    def imports(name, seen):
        for dep in re.findall(r'from "(?:/static|\.)/([\w-]+\.js)"', (STATIC / name).read_text()):
            if dep not in seen:
                seen.add(dep)
                imports(dep, seen)
        return seen

    for page, script in {"index": "dashboard.js", "audit": "audit.js", "performance": "performance.js",
                         "settings": "settings.js", "process": "process.js"}.items():
        html = (STATIC / f"{page}.html").read_text()
        assert set(re.findall(r'rel="modulepreload" href="/static/([\w-]+\.js)"', html)) == imports(script, {script}), page


def test_orbit_names_are_off_until_the_owner_turns_them_on():
    """Ruang kontrol: nama di samping bulatan bawaan mati (juga sebelum script jalan), pilihan diingat."""
    html = (STATIC / "process.html").read_text()
    assert re.search(r'class="card pr-scene no-names" id="scene-box"', html)
    switch = re.search(r'<input[^>]*id="scene-names"[^>]*>', html).group()
    assert 'role="switch"' in switch and "checked" not in switch
    assert ".no-names .pr-labels { visibility: hidden; }" in (STATIC / "app.css").read_text()
    js = (STATIC / "process.js").read_text()
    assert 'localStorage.getItem(NAMES_KEY) === "1"' in js and "localStorage.setItem(NAMES_KEY" in js
