"""Color schemes (editor-style palettes): files, readability, wiring and the apply logic (under node)."""
import json
import os
import re
import shutil
import subprocess

import pytest

from app import main as m
from test_app import env, make  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(__file__))
STATIC = os.path.join(ROOT, "app", "static")
VARS = ["bg", "sheet", "ink", "ink2", "rule", "press", "head", "flame", "flame-ink", "cool", "cool-ink", "alert", "ok"]


def _read(name):
    return open(os.path.join(STATIC, name), encoding="utf-8").read()


def _rgb(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def _lum(h):
    r, g, b = [(c / 255 / 12.92 if c / 255 <= .04045 else ((c / 255 + .055) / 1.055) ** 2.4) for c in _rgb(h)]
    return .2126 * r + .7152 * g + .0722 * b


def _cr(a, b):
    x, y = _lum(a), _lum(b)
    return (max(x, y) + .05) / (min(x, y) + .05)


def _mix(a, b, t):
    x, y = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(round(x[i] + (y[i] - x[i]) * t) for i in range(3))


def _schemes_css():
    css, out = _read("schemes.css"), {}
    for sid, body in re.findall(r":root\[data-scheme=([a-z-]+)\]\{([^}]*)\}", css):
        out[sid] = dict(kv.split(":", 1) for kv in body.split(";") if kv)
    shaded = {sid: dict(kv.split(":", 1) for kv in body.split(";") if kv)
              for sid, body in re.findall(r":root\[data-scheme=([a-z-]+)\]\[data-aptint\],:root\[data-scheme=[a-z-]+\]\[data-apzone\]\{([^}]*)\}", css)}
    return out, shaded


def _schemes_js():
    js = _read("schemes.js")
    return json.loads(js[js.index("var S = ") + 8:js.index(";\n  var h")])


def _ramp_colors():
    idx = _read("index.html")
    cols = set()
    for pal in re.findall(r"pal: \[([^\]]*)\]", idx):
        cols.update(re.findall(r"#[0-9a-fA-F]{6}", pal)[:3])      # cold, mild, hot (the 4th is the accent)
    return cols


def test_every_scheme_is_complete_and_consistent():
    css, shaded = _schemes_css()
    js = _schemes_js()
    assert len(js) >= 12 and set(js) == set(css) == set(shaded)
    for sid, (name, mode, head, sw) in js.items():
        c = css[sid]
        assert [k for k in VARS if "--" + k not in c] == [], sid
        assert all(re.fullmatch(r"#[0-9a-f]{6}", v) for k, v in c.items() if k != "color-scheme"), sid
        assert c["color-scheme"] == mode and mode in ("dark", "light"), sid
        assert (mode == "dark") == (_lum(c["--bg"]) < .2), f"{sid}: mode does not match the background"
        assert head == c["--head"] and sw == [c["--bg"], c["--sheet"], c["--ink"], c["--flame"], c["--cool"], c["--ok"]], sid
        assert name and re.fullmatch(r"[a-z]+(-[a-z]+)*", sid)


def test_schemes_are_readable_also_under_temperature_shading():
    css, shaded = _schemes_css()
    ramps = _ramp_colors()
    assert len(ramps) > 20
    mx = {"dark": .22, "light": .30}
    assert "--tint-max:22%" in _read("schemes.css") and "--tint-max:30%" in _read("schemes.css")
    for sid, c in css.items():
        g = {k: c["--" + k] for k in VARS}
        for base in ("bg", "sheet", "press"):
            assert _cr(g["ink"], g[base]) >= 7, f"{sid}: text on {base}"
            assert _cr(g["ink2"], g[base]) >= 4.5, f"{sid}: dim text on {base}"
        for k in ("flame-ink", "cool-ink", "alert", "ok"):
            for base in ("bg", "sheet"):
                assert _cr(g[k], g[base]) >= 4.5, f"{sid}: {k} on {base}"
        assert _cr("#e7f1f4", g["head"]) >= 7, f"{sid}: header text"
        ink, ink2 = shaded[sid]["--ink"], shaded[sid]["--ink2"]
        for r in ramps:
            for base in ("bg", "sheet"):
                t = _mix(g[base], r, mx[c["color-scheme"]])
                assert _cr(ink, t) >= 6, f"{sid}: shaded text on {base} + {r}"
                assert _cr(ink2, t) >= 4.5, f"{sid}: shaded dim text on {base} + {r}"


def test_every_page_loads_the_schemes_and_the_files_are_served(env):
    for page in ("index.html", "docs.html"):
        src = _read(page)
        assert '<script src="/assets/schemes.js"></script>' in src and '<link rel="stylesheet" href="/assets/schemes.css">' in src, page
        assert src.index("/assets/schemes.js") < src.index("<style>"), "the scheme script must run before the page is drawn"
    c = make(env, read_only=True); c.poll_once()
    cl = m.create_app(c).test_client()
    page = cl.get("/changelog").data.decode()
    assert "/assets/schemes.js" in page and "/assets/schemes.css" in page
    assert cl.get("/assets/schemes.css").status_code == 200 and cl.get("/assets/schemes.js").status_code == 200
    assert "text/css" in cl.get("/assets/schemes.css").content_type


def test_picker_and_docs_cover_every_scheme():
    idx, docs, js = _read("index.html"), _read("docs.html"), _schemes_js()
    assert 'id="cs_pick"' in idx and 'data-help="cs_pick"' in idx and "cs_pick: [" in idx
    assert 'id="color-schemes"' in docs and 'href="#color-schemes"' in docs
    for sid, (name, *_rest) in js.items():
        assert name in docs, f"{name} is not listed in the help page"


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_apply_logic(tmp_path):
    harness = tmp_path / "t.js"
    harness.write_text(r'''
const fs = require("fs"), assert = require("assert");
function run(store) {
  const meta = {content: ""}, h = {dataset: {}};
  global.document = {documentElement: h, querySelector: () => meta};
  global.localStorage = {getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; }};
  global.window = {};
  eval(fs.readFileSync(process.argv[2], "utf8"));
  return {h, meta, w: global.window};
}
let r = run({});                                          // nothing saved: the app's own dark colors
assert.strictEqual(r.h.dataset.theme, "dark"); assert.strictEqual(r.h.dataset.scheme, undefined); assert.strictEqual(r.meta.content, "#0d1a20");
r = run({"czii-theme": "light"}); assert.strictEqual(r.h.dataset.theme, "light"); assert.strictEqual(r.meta.content, "#10252e");
r = run({"czii-scheme": "dracula", "czii-theme": "light"});    // a scheme decides dark or light, not the saved switch
assert.strictEqual(r.h.dataset.scheme, "dracula"); assert.strictEqual(r.h.dataset.theme, "dark"); assert.strictEqual(r.meta.content, r.w.CZSCHEMES.dracula[2]);
r = run({"czii-scheme": "solarized-light"}); assert.strictEqual(r.h.dataset.theme, "light");
r = run({"czii-scheme": "not-a-scheme"}); assert.strictEqual(r.h.dataset.scheme, undefined); assert.strictEqual(r.h.dataset.theme, "dark");
r = run({}); r.w.czApplyScheme("nord");
assert.strictEqual(r.h.dataset.scheme, "nord"); assert.strictEqual(localStorage.getItem("czii-scheme"), "nord");
r.w.czApplyScheme("");                                    // back to default: saved, then removed
assert.strictEqual(r.h.dataset.scheme, undefined); assert.strictEqual(localStorage.getItem("czii-scheme"), null); assert.strictEqual(r.h.dataset.theme, "dark");
r.w.czApplyScheme("<script>");                            // junk is ignored
assert.strictEqual(r.h.dataset.scheme, undefined);
console.log("ok");
''', encoding="utf-8")
    r = subprocess.run(["node", str(harness), os.path.join(STATIC, "schemes.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr


def test_zone_line_colors_are_visible_on_every_theme():
    idx = _read("index.html")
    dark = re.search(r"^:root\{(--z1:[^}]*)\}", idx, re.M).group(1)
    light = re.search(r"^:root\[data-theme=light\]\{(--z1:[^}]*)\}", idx, re.M).group(1)
    pal = {k: dict(re.findall(r"--(z\d):(#[0-9a-f]{6})", v)) for k, v in (("dark", dark), ("light", light))}
    assert all(len(p) == 8 for p in pal.values())
    css, _ = _schemes_css()
    for sid, c in css.items():
        for z, col in pal[c["color-scheme"]].items():
            for base in ("bg", "sheet"):
                assert _cr(col, c["--" + base]) >= 3, f"{sid}: {z} {col} on {base}"
    for z, col in pal["dark"].items():
        assert _cr(col, "#101e25") >= 3, z
    for z, col in pal["light"].items():
        assert _cr(col, "#f7fafb") >= 3, z
    # the eight lines must also be different from one another
    assert len(set(pal["dark"].values())) == 8 and len(set(pal["light"].values())) == 8
