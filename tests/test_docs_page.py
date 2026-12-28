"""The help page: its contents list and its search box."""
import collections
import os
import re

ROOT = os.path.dirname(os.path.dirname(__file__))
DOCS = open(os.path.join(ROOT, "app", "static", "docs.html"), encoding="utf-8").read()


def _nav():
    return DOCS[DOCS.index('<nav class="toc"'):DOCS.index("</nav>")]


def test_every_section_is_in_the_contents_exactly_once():
    listed = re.findall(r'href="#([\w-]+)"', _nav())
    sections = re.findall(r'<section id="([\w-]+)">', DOCS)
    assert not [s for s in sections if s not in listed], "sections missing from the contents list"
    dupes = [k for k, v in collections.Counter(listed).items() if v > 1]
    assert not dupes, f"listed more than once: {dupes}"


def test_contents_links_point_at_real_targets():
    ids = set(re.findall(r'\bid="([\w-]+)"', DOCS))
    assert not [a for a in re.findall(r'href="#([\w-]+)"', _nav()) if a not in ids]


def test_no_duplicate_ids():
    ids = re.findall(r'\bid="([\w-]+)"', DOCS)
    assert not [k for k, v in collections.Counter(ids).items() if v > 1]


def test_contents_is_grouped_into_collapsible_groups():
    groups = re.findall(r"<details[^>]*>(.*?)</details>", _nav(), re.S)
    assert len(groups) >= 8
    for g in groups:
        assert "<summary>" in g and '<a href="#' in g, "every group needs a heading and at least one link"
    # nothing sits outside a group
    assert "<a " not in re.sub(r"<details.*?</details>", "", _nav(), flags=re.S)


def test_contents_scrolls_instead_of_running_off_the_screen():
    css = DOCS[DOCS.index("nav.toc{"):]
    rule = css[:css.index("}")]
    assert "position:sticky" in rule and "max-height:calc(100vh" in rule and "overflow:auto" in rule


def test_search_box_is_first_and_sticks_to_the_top():
    assert DOCS.index('class="bar"') < DOCS.index('<nav class="toc"') < DOCS.index("<main>")
    bar = DOCS[DOCS.index(".bar{"):]
    assert "position:sticky" in bar[:bar.index("}")] and "top:0" in bar[:bar.index("}")]
    assert re.search(r'<input id="q" type="search"[^>]*aria-label="[^"]+"', DOCS)
    assert 'id="qres"' in DOCS and 'id="tocbtn"' in DOCS and 'role="status"' in DOCS


def test_anchors_clear_the_sticky_bar():
    assert "scroll-margin-top:calc(var(--bar)" in DOCS


def test_search_covers_the_whole_page_not_just_headings():
    js = DOCS[DOCS.rindex("<script>"):]
    # it indexes section text, sub-headings and table rows, and highlights hits in the page
    for needle in ('querySelectorAll("section")', 'tagName==="H3"', 'querySelectorAll("tr")', "mark.hit", "createTreeWalker"):
        assert needle in js, needle
    assert "slice(0,2)" not in js and "length<2" in js


def test_code_and_pre_blocks_cannot_widen_the_page():
    assert re.search(r"\npre\{[^}]*overflow-x:auto", DOCS)
    assert re.search(r"code,kbd\{overflow-wrap:anywhere", DOCS)
