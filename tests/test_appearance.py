"""Appearance themes (engine is JavaScript, run under node), version number and changelog."""
import os
import re
import shutil
import subprocess

import pytest

from app import main as m
from test_app import env, make  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(__file__))
INDEX = os.path.join(ROOT, "app", "static", "index.html")


def _engine_source():
    src = open(INDEX, encoding="utf-8").read()
    return src[src.index("/* appearance:start */"):src.index("/* appearance:end */")] + "\nmodule.exports = CZAP;\n"


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_theme_engine(tmp_path):
    eng = tmp_path / "engine.js"
    eng.write_text(_engine_source(), encoding="utf-8")
    r = subprocess.run(["node", os.path.join(ROOT, "tests", "appearance.test.js"), str(eng)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.startswith("ok")


def test_page_markup_is_wired():
    src = open(INDEX, encoding="utf-8").read()
    for needle in ('id="apfx"', 'id="apmark"', 'id="ap_dlg"', 'class="ver"', 'class="ver verfoot"', "czii-ap-cache", "data-aptint", "znote vents"):
        assert needle in src, needle
    # every holiday and season theme is reachable from the page's own table
    ids = re.findall(r"^    (\w+): \{name: ", _engine_source(), re.M)
    assert {"standard", "spring", "summer", "fall", "winter", "christmas", "thanksgiving", "halloween"} <= set(ids)


def test_version_matches_the_changelog_and_is_served(env):
    v = open(os.path.join(ROOT, "app", "VERSION"), encoding="utf-8").read().strip()
    assert re.fullmatch(r"\d+\.\d+", v), "versions are MAJOR.MINOR"
    log = open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()
    top = re.search(r"^## \[(\d+\.\d+)\]", log, re.M).group(1)
    assert top == v, f"CHANGELOG.md newest entry is {top} but app/VERSION is {v}"
    assert m.APP_VERSION == v
    c = make(env); c.poll_once()
    assert c.snapshot()["version"] == v
    cl = m.create_app(c).test_client()
    r = cl.get("/changelog.md")
    assert r.status_code == 200 and r.mimetype == "text/markdown" and "# Changelog" in r.get_data(as_text=True)


def test_changelog_renderer_escapes_and_structures():
    from app import changelogview as cv
    md = ("# Changelog\n\nIntro with `code` and **bold**.\n\n---\n\n## [2.1] - 2026-01-02\n\n### Added\n"
          "- First <script>alert(1)</script> item\n  - Nested `x < y`\n- **Second** [link](https://example.com) and [bad](javascript:alert(1))\n\n"
          "## [2.0] - Unreleased\n\nPlain paragraph.\n")
    intro, rest = cv._split_intro(md)
    body, versions = cv.render_body(rest)
    assert versions == [("2.1", "2026-01-02"), ("2.0", "Unreleased")]
    assert "<script>" not in body and "&lt;script&gt;" in body                    # page text is escaped
    assert "<code>x &lt; y</code>" in body and "<b>Second</b>" in body
    assert 'href="https://example.com"' in body and "javascript:" not in body.replace("[bad](javascript:alert(1))", "")
    assert body.count("<ul>") == 2 and body.count("</ul>") == 2 and body.count('<section class="card"') == 2
    assert 'id="v2-1"' in body and 'class="vdate unrel"' in body
    assert "<b>bold</b>" in cv.render_body(intro)[0]


def test_changelog_page_has_the_apps_sidebar(env):
    from test_app import make
    c = make(env); cl = m.create_app(c).test_client()
    r = cl.get("/changelog")
    assert r.status_code == 200 and r.mimetype == "text/html"
    page = r.get_data(as_text=True)
    for tab in ("home", "weather", "sched", "history", "system"):
        assert f'href="/#{tab}"' in page, tab                                   # sidebar links back into the app
    assert f">v{m.APP_VERSION}<" in page and 'class="card"' in page and 'class="jump"' in page
    assert "<button" not in page.split("<main>")[0].split('class="rail"')[1]    # links, not buttons
    # the version link in the app opens it in the same tab
    assert 'class="ver" href="/changelog"' in open(INDEX, encoding="utf-8").read()


def test_changelog_dates_are_in_order():
    """Newest first everywhere: versions, and the dated day headings inside a release."""
    log = open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()
    releases = re.split(r"^## \[", log, flags=re.M)[1:]
    versions = [tuple(int(x) for x in r.split("]")[0].split(".")) for r in releases]
    assert versions == sorted(versions, reverse=True), "releases must be newest first"
    dated = [re.search(r"\] - (\d{4}-\d\d-\d\d)", r) for r in releases]
    dates = [d.group(1) for d in dated if d]
    assert dates == sorted(dates, reverse=True), "release dates must not increase going down the page"
    for r in releases:
        days = re.findall(r"^### (\d{4}-\d\d-\d\d)", r, re.M)
        assert days == sorted(days, reverse=True) and len(days) == len(set(days)), f"day headings must be newest first: {days}"


def test_history_readout_includes_the_outside_temperature():
    src = open(INDEX, encoding="utf-8").read()
    i = src.index("const move = ev =>")
    block = src[i:src.index("svg.onpointermove", i)]
    assert "d0.outside" in block and "outside ${" in block, "the readout must report the outdoor temperature"
    assert "<code>Fri 12:32 PM: 68&deg;, heat 68&deg;, cool 72&deg;, outside 44&deg;</code>" in open(
        os.path.join(ROOT, "app", "static", "docs.html"), encoding="utf-8").read()


def test_app_title_is_configurable_and_escaped(env, monkeypatch):
    import json
    c = make(env, read_only=True); c.poll_once()
    cl = m.create_app(c).test_client()
    assert b"<h1><i id=\"apmark\" aria-hidden=\"true\"></i>Home comfort</h1>" in cl.get("/").data
    monkeypatch.setenv("APP_TITLE", "Casa <b>Gill</b> & Co")
    for path in ("/", "/docs", "/changelog"):
        body = cl.get(path).data.decode()
        assert "Casa &lt;b&gt;Gill&lt;/b&gt; &amp; Co" in body and "<b>Gill</b>" not in body, path
        assert "Home comfort" not in body, path
    man = json.loads(cl.get("/assets/manifest.webmanifest").data)
    assert man["name"] == "Casa <b>Gill</b> & Co" and len(man["short_name"]) <= 12
    monkeypatch.setenv("APP_TITLE", "x" * 80 + "\n\t")
    assert m.app_title() == "x" * 40
    monkeypatch.setenv("APP_TITLE", "   ")
    assert m.app_title() == "Home comfort"
