"""The files GitHub reads: CI workflow, Dependabot, issue forms, SECURITY.md."""
import os
import re

import yaml

ROOT = os.path.dirname(os.path.dirname(__file__))


def _load(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return yaml.safe_load(f)


def test_ci_workflow_runs_the_tests_and_builds_the_image():
    wf = _load(".github", "workflows", "ci.yml")
    triggers = wf.get("on", wf.get(True))                       # PyYAML reads a bare `on` as True
    assert "pull_request" in triggers and triggers["push"]["branches"] == ["main"]
    assert wf["permissions"] == {"contents": "read"}, "the workflow should only be able to read the repository"
    jobs = wf["jobs"]
    steps = lambda j: " ".join(str(s.get("run", "")) + str(s.get("uses", "")) for s in jobs[j]["steps"])
    assert "pytest tests" in steps("test") and "requirements.txt" in steps("test")
    assert "setup-node" in steps("test") and "setup-python" in steps("test")
    assert "docker build" in steps("image") and "/opt/cz2/LICENSE" in steps("image")
    py = [s for s in jobs["test"]["steps"] if "setup-python" in str(s.get("uses", ""))][0]
    dockerfile = open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read()
    assert "bookworm" in dockerfile and str(py["with"]["python-version"]) == "3.11", "CI should test the container's Python (Debian bookworm: 3.11)"
    for j in jobs.values():
        assert all(not re.search(r"@(main|master|latest)$", str(s.get("uses", ""))) for s in j["steps"]), "pin actions to a version"


def test_dependabot_covers_every_ecosystem_in_use():
    cfg = _load(".github", "dependabot.yml")
    eco = {u["package-ecosystem"] for u in cfg["updates"]}
    assert eco == {"pip", "docker", "github-actions"}
    assert os.path.exists(os.path.join(ROOT, "requirements.txt")) and os.path.exists(os.path.join(ROOT, "Dockerfile"))


def test_issue_forms_are_valid_and_warn_about_secrets():
    cfg = _load(".github", "ISSUE_TEMPLATE", "config.yml")
    assert cfg["blank_issues_enabled"] is False
    for name in ("bug_report.yml", "feature_request.yml"):
        form = _load(".github", "ISSUE_TEMPLATE", name)
        assert form["name"] and form["description"] and form["body"], name
        ids = [b["id"] for b in form["body"] if "id" in b]
        assert len(ids) == len(set(ids)), f"{name}: duplicate field ids"
    bug = _load(".github", "ISSUE_TEMPLATE", "bug_report.yml")
    text = yaml.dump(bug)
    assert "SECURITY.md" in text and "Remove secrets" in text and "coordinates" in text
    assert [b for b in bug["body"] if b.get("id") == "redacted"][0]["attributes"]["options"][0]["required"] is True


def test_security_policy_has_the_essentials_and_no_placeholders():
    s = open(os.path.join(ROOT, "SECURITY.md"), encoding="utf-8").read()
    for needle in ("Report a vulnerability", "Supported versions", "in scope", "out of scope", "READ_ONLY", "ALLOW_NO_AUTH",
                   "https://github.com/ronisaacson/cz2"):
        assert needle.lower() in s.lower(), needle
    for repo_file in ("SECURITY.md", "README.md", ".github/workflows/ci.yml"):
        text = open(os.path.join(ROOT, repo_file), encoding="utf-8").read()
        assert not re.search(r"OWNER|YOUR[-_ ]?(NAME|USER)|TODO|CHANGEME@", text), f"placeholder left in {repo_file}"
    assert "SECURITY.md" in open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()


def test_release_workflow_publishes_only_after_ci_and_checks_the_tag():
    wf = _load(".github", "workflows", "release.yml")
    triggers = wf.get("on", wf.get(True))
    assert triggers["push"]["tags"] == ["v[0-9]+.[0-9]+"] and "branches" not in triggers["push"]
    assert wf["permissions"] == {"contents": "read"}
    assert wf["jobs"]["ci"]["uses"] == "./.github/workflows/ci.yml" and wf["jobs"]["publish"]["needs"] == "ci"
    ci = _load(".github", "workflows", "ci.yml")
    assert "workflow_call" in ci.get("on", ci.get(True)), "ci.yml must be callable from the release workflow"
    pub = wf["jobs"]["publish"]
    assert pub["permissions"] == {"contents": "write", "packages": "write"}, "only what publishing needs"
    text = yaml.dump(pub["steps"])
    assert "app/VERSION" in text and "release_notes.py" in text and "ghcr.io" in text
    build = [s for s in pub["steps"] if "build-push-action" in str(s.get("uses", ""))][0]["with"]
    assert build["push"] is True and "linux/amd64" in build["platforms"] and "linux/arm64" in build["platforms"]
    assert all(not re.search(r"@(main|master|latest)$", str(s.get("uses", ""))) for s in pub["steps"])
    assert "GITHUB_REPOSITORY,," in text, "registry names must be lower case"


def test_release_notes_come_from_the_changelog(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("release_notes", os.path.join(ROOT, "scripts", "release_notes.py"))
    rn = importlib.util.module_from_spec(spec); spec.loader.exec_module(rn)
    text = "# Changelog\n\n## [2.1] - 2026-02-02\n\nSmall fix.\n\n### Fixed\n- a thing\n\n---\n\n## [2.0] - 2026-01-01\n\n### Added\n- big thing\n"
    assert rn.notes("2.1", text) == "Small fix.\n\n### Fixed\n- a thing\n"
    assert rn.notes("2.0", text) == "### Added\n- big thing\n"
    import pytest
    with pytest.raises(SystemExit, match="no entry"):
        rn.notes("9.9", text)
    with pytest.raises(SystemExit, match="Unreleased"):
        rn.notes("3.0", text.replace("## [2.1] - 2026-02-02", "## [3.0] - Unreleased\n\n- x\n\n## [2.1] - 2026-02-02"))
    # the newest dated entry of the real changelog produces notes
    real = open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()
    dated = re.findall(r"^## \[(\d+\.\d+)\] - (?!Unreleased)", real, re.M)[0]
    assert rn.notes(dated, real).strip()


def test_unraid_template_points_at_the_published_image_and_its_own_file():
    import xml.etree.ElementTree as ET
    path = os.path.join(ROOT, "templates", "czii-controller.xml")
    t = ET.parse(path).getroot()
    repo = t.findtext("Repository")
    assert re.fullmatch(r"ghcr\.io/[a-z0-9-]+/comfortzone-ii-controller:latest", repo), repo
    slug = repo[len("ghcr.io/"):].split(":")[0]
    assert t.findtext("Project") == f"https://github.com/{slug}" and t.findtext("Support") == f"https://github.com/{slug}/issues"
    assert t.findtext("TemplateURL") == f"https://raw.githubusercontent.com/{slug}/main/templates/czii-controller.xml"
    assert t.findtext("Name") == "czii-controller"
    names = {c.get("Name") for c in t.findall("Config")}
    assert {"APP_TITLE", "READ_ONLY", "CZ2_CONNECT", "CZ2_ZONES"} <= names
    # the README and the Compose example name the same image as the release workflow publishes
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    assert f"ghcr.io/{slug}" in readme and f"raw.githubusercontent.com/{slug}/main/templates/czii-controller.xml" in readme
    assert f"ghcr.io/{slug}:latest" in open(os.path.join(ROOT, "docker-compose.example.yml"), encoding="utf-8").read()
    assert "my-czii-controller.xml" not in readme.split("Building it yourself")[0].replace("templates-user/my-czii-controller.xml", "")


def test_logo_files_are_shipped_and_wired_in():
    import json
    import struct
    import xml.etree.ElementTree as ET
    def png_size(p):
        with open(p, "rb") as f:
            h = f.read(24)
        assert h[:8] == b"\x89PNG\r\n\x1a\n", p
        return struct.unpack(">II", h[16:24])
    svg = open(os.path.join(ROOT, "docs", "logo", "logo.svg"), encoding="utf-8").read()
    ET.fromstring(svg)
    assert "<text" not in svg and "font-family" not in svg, "logo text must be outlined so it needs no font"
    assert svg == open(os.path.join(ROOT, "app", "static", "icon.svg"), encoding="utf-8").read()
    assert png_size(os.path.join(ROOT, "docs", "logo", "icon-512.png")) == (512, 512)
    assert png_size(os.path.join(ROOT, "docs", "logo", "social-preview.png")) == (1280, 640)
    static = os.path.join(ROOT, "app", "static")
    assert png_size(os.path.join(static, "icon-192.png")) == (192, 192)
    assert png_size(os.path.join(static, "icon-maskable-512.png")) == (512, 512)
    assert png_size(os.path.join(static, "apple-touch-icon.png")) == (180, 180)
    for icon in json.load(open(os.path.join(static, "manifest.webmanifest")))["icons"]:
        assert os.path.exists(os.path.join(static, icon["src"].rsplit("/", 1)[1])), icon
    for page in ("index.html", "docs.html"):
        html = open(os.path.join(static, page), encoding="utf-8").read()
        assert "/assets/apple-touch-icon.png" in html and "/assets/icon-192.png" in html, page
    assert "/assets/apple-touch-icon.png" in open(os.path.join(ROOT, "app", "changelogview.py"), encoding="utf-8").read()
    # the Unraid template icon is this repo's own logo, not a borrowed one
    tpl = ET.parse(os.path.join(ROOT, "templates", "czii-controller.xml")).getroot()
    slug = tpl.findtext("Repository")[len("ghcr.io/"):].split(":")[0]
    assert tpl.findtext("Icon") == f"https://raw.githubusercontent.com/{slug}/main/docs/logo/icon-512.png"
    assert "docs/logo/icon-512.png" in open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()


def test_community_applications_files():
    import xml.etree.ElementTree as ET
    prof = ET.parse(os.path.join(ROOT, "ca_profile.xml")).getroot()
    assert prof.tag == "CommunityApplications" and (prof.findtext("Profile") or "").strip()
    assert prof.find("Github") is None, "Github is not a ca_profile.xml field"
    tpl = ET.parse(os.path.join(ROOT, "templates", "czii-controller.xml")).getroot()
    for tag in ("Name", "Repository", "Overview", "Support", "Project", "Category", "Icon", "TemplateURL", "ExtraSearchTerms"):
        assert (tpl.findtext(tag) or "").strip(), tag
    assert tpl.find("Requires") is None
    tz = [c for c in tpl.findall("Config") if c.get("Name") == "TZ"][0]
    assert tz.get("Default") == "UTC" and tz.text == "UTC"
    assert not os.path.exists(os.path.join(ROOT, "unraid"))


def test_zones_fold_on_phones_only():
    src = open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8").read()
    assert 'matchMedia("(max-width:600px)")' in src and "zoneOpen" in src
    assert ".zone.fold .zbody{display:none}" in src
    # the fold classes come from script, so a wide screen never gets them
    assert 'phone.matches ? " canfold"' in src and "const fold = phone.matches &&" in src
    docs = open(os.path.join(ROOT, "app", "static", "docs.html"), encoding="utf-8").read()
    assert 'id="zone-fold"' in docs


def test_history_chart_has_zone_picker_and_hover_logic():
    src = open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8").read()
    for needle in ('id="h_zones"', "histSel", "czii-hist-zones", ".zg.inband", ".chart.hov-any", "Selected zones, as data", "zone=${zarg}"):
        assert needle in src, needle
    assert 'id="h_zone"' not in src
    docs = open(os.path.join(ROOT, "app", "static", "docs.html"), encoding="utf-8").read()
    assert "Where bands overlap" in docs and "only when exactly one zone" in docs


def test_readme_links_to_the_community_applications_listing():
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    assert "https://ca.unraid.net/apps/czii-controller-1pt28w11ky6ox1" in readme
    assert "unraid.net/community/apps" not in readme
