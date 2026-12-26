#!/usr/bin/env python3
"""Print the CHANGELOG.md section of one version, for the notes of a GitHub release.

    python3 scripts/release_notes.py 3.10

Refuses a version that is missing or still marked "Unreleased", so a release is never cut before its date is set.
"""
import os
import re
import sys

CHANGELOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "CHANGELOG.md")


def notes(version, text):
    m = re.search(r"^## \[%s\]\s*-\s*(.+)$" % re.escape(version), text, re.M)
    if not m:
        raise SystemExit(f"CHANGELOG.md has no entry for version {version}")
    if m.group(1).strip().lower() == "unreleased":
        raise SystemExit(f"version {version} is still marked Unreleased in CHANGELOG.md: set its date first")
    rest = text[m.end():]
    nxt = re.search(r"^## \[", rest, re.M)
    body = rest[:nxt.start()] if nxt else rest
    body = re.sub(r"\n---\s*$", "", body.strip()).strip()
    if not body:
        raise SystemExit(f"the changelog entry for {version} is empty")
    return f"{body}\n"


if __name__ == "__main__":
    if len(sys.argv) != 2 or not re.fullmatch(r"\d+\.\d+", sys.argv[1]):
        raise SystemExit("usage: release_notes.py MAJOR.MINOR")
    with open(CHANGELOG, encoding="utf-8") as f:
        sys.stdout.write(notes(sys.argv[1], f.read()))
