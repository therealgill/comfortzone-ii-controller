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
