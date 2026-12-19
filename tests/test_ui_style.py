import re
from pathlib import Path

STATIC = Path("bot/web/static")
TOKENS = {"--bg": "#000000", "--surface": "#16181c", "--line": "#2f3336", "--text": "#e7e9ea",
          "--muted": "#71767b", "--up": "#00ba7c", "--down": "#f4212e", "--accent": "#1d9bf0"}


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
    # Hanya string yang seluruhnya warna ("#fff", '#1d9bf0') atau rgb()/rgba(); selector seperti "#tf" tidak cocok.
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
    assert "--accent-hover: #1a8cd8" in _root_block((STATIC / "app.css").read_text())


def test_palette_matches_css():
    root = _root_block((STATIC / "app.css").read_text())
    shell = (STATIC / "shell.js").read_text()
    block = re.search(r"PALETTE\s*=\s*\{(.*?)\};", shell, re.S).group(1)
    for key in ("bg", "surface", "line", "text", "muted", "up", "down", "accent"):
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


def test_cycle_layer_buttons_match_defaults():
    """Every Cycle toggle button has a layer default, and long/short signals toggle separately."""
    html = (STATIC / "cycle.html").read_text()
    js = (STATIC / "cycle.js").read_text()
    buttons = set(re.findall(r'data-layer="(\w+)"', html))
    defaults = set(re.findall(r"(\w+): true", re.search(r"LAYER_DEFAULT = \{([^}]*)\}", js).group(1)))
    assert {"long", "short"} <= buttons
    assert buttons == defaults
