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
