"""Renders CHANGELOG.md as a page that looks like the rest of the app (header, left sidebar, theme).
Only the small Markdown subset the changelog uses is supported: headings, bullet lists (nested),
bold, inline code, links, rules and paragraphs. Everything is HTML-escaped first."""
import html
import re

_INLINE_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_VERSION = re.compile(r"^\[(\d+\.\d+)\]\s*-\s*(.+)$")


def _inline(text):
    t = html.escape(text, quote=False)
    codes = []
    t = _INLINE_CODE.sub(lambda m: codes.append(m.group(1)) or f"\0{len(codes) - 1}\0", t)   # keep code literal
    t = _BOLD.sub(r"<b>\1</b>", t)
    t = _LINK.sub(lambda m: f'<a href="{html.escape(m.group(2), quote=True)}">{m.group(1)}</a>'
                  if re.match(r"^(https?://|/|#)", m.group(2)) else m.group(0), t)
    return re.sub(r"\0(\d+)\0", lambda m: f"<code>{codes[int(m.group(1))]}</code>", t)


def render_body(md):
    """-> (html, [(version, date)]) with each `## [x.y] - date` section wrapped in its own card."""
    out, versions = [], []
    lists = []                      # stack of open list indents
    para = []
    in_card = False

    def flush_para():
        if para:
            out.append("<p>" + _inline(" ".join(para)) + "</p>")
            para.clear()

    def close_lists(to=-1):
        while lists and lists[-1] > to:
            out.append("</li></ul>")
            lists.pop()

    for raw in md.splitlines():
        line = raw.rstrip()
        m = re.match(r"^(\s*)[-*]\s+(.*)$", line)
        if m:
            flush_para()
            ind = len(m.group(1))
            if not lists or ind > lists[-1]:
                out.append("<ul><li>")
                lists.append(ind)
            else:
                close_lists(ind)
                if lists and lists[-1] == ind:
                    out.append("</li><li>")
                else:
                    out.append("<ul><li>")
                    lists.append(ind)
            out.append(_inline(m.group(2)))
            continue
        if lists and line.strip() and line.startswith(" ") and not re.match(r"^\s*[-*]\s", line):
            out.append(" " + _inline(line.strip()))            # wrapped continuation of a list item
            continue
        close_lists()
        if not line.strip():
            flush_para()
            continue
        if line.strip() == "---":
            flush_para()
            continue
        h = re.match(r"^(#{1,4})\s+(.*)$", line)
        if h:
            flush_para()
            level, text = len(h.group(1)), h.group(2).strip()
            if level == 2:
                if in_card:
                    out.append("</section>")
                v = _VERSION.match(text)
                if v:
                    versions.append((v.group(1), v.group(2)))
                    vid = "v" + v.group(1).replace(".", "-")
                    date = v.group(2)
                    unrel = date.lower().startswith("unreleased")
                    out.append(f'<section class="card" id="{vid}"><h2><span class="vtag">v{html.escape(v.group(1))}</span>'
                               f'<span class="vdate{" unrel" if unrel else ""}">{html.escape(date)}</span></h2>')
                else:
                    out.append(f'<section class="card"><h2>{_inline(text)}</h2>')
                in_card = True
            else:
                out.append(f"<h{level}>{_inline(text)}</h{level}>")
            continue
        para.append(line.strip())
    flush_para()
    close_lists()
    if in_card:
        out.append("</section>")
    return "\n".join(out), versions


def _split_intro(md):
    """The text before the first version heading is the page intro (title, versioning rules)."""
    i = re.search(r"^## \[\d", md, re.M)
    return (md[:i.start()], md[i.start():]) if i else (md, "")


def rail_from_index(index_html):
    """The app's own sidebar markup, turned into links back to each tab."""
    m = re.search(r'<nav class="rail" id="tabs".*?</nav>', index_html, re.S)
    if not m:
        return ""
    nav = m.group(0)
    nav = re.sub(r'<button data-t="(\w+)"[^>]*?(title="[^"]*")?[^>]*>(.*?)</button>',
                 lambda b: f'<a class="tab" href="/#{b.group(1)}" {b.group(2) or ""}>{b.group(3)}</a>', nav, flags=re.S)
    nav = nav.replace(' id="tabs"', "")
    return re.sub(r'<a class="ver"[^>]*></a>', "", nav)


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<script>
  (function(){var t=null;try{t=localStorage.getItem("czii-theme")}catch(e){}
  var h=document.documentElement;h.dataset.theme=t==="light"?"light":"dark";
  try{var c=JSON.parse(localStorage.getItem("czii-ap-cache")||"null");
    if(c){for(var k in c.vars)h.style.setProperty(k,c.vars[k]);(c.attrs||[]).forEach(function(a){if(a==="data-aptint")h.setAttribute(a,"")});if(c.mode)h.dataset.apmode=c.mode}}catch(e){}})();
</script>
<script src="/assets/schemes.js"></script>
<link rel="icon" href="/assets/icon.svg" type="image/svg+xml">
<link rel="icon" href="/assets/icon-192.png" type="image/png" sizes="192x192">
<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png">
<title>Changelog · Home comfort</title>
<style>
@font-face{font-family:"Barlow";font-weight:400;font-display:swap;src:url(/assets/fonts/barlow-latin-400-normal.woff2) format("woff2")}
@font-face{font-family:"Barlow";font-weight:500;font-display:swap;src:url(/assets/fonts/barlow-latin-500-normal.woff2) format("woff2")}
@font-face{font-family:"Barlow";font-weight:600;font-display:swap;src:url(/assets/fonts/barlow-latin-600-normal.woff2) format("woff2")}
@font-face{font-family:"Barlow Semi Condensed";font-weight:500;font-display:swap;src:url(/assets/fonts/barlow-semi-condensed-latin-500-normal.woff2) format("woff2")}
@font-face{font-family:"Barlow Semi Condensed";font-weight:600;font-display:swap;src:url(/assets/fonts/barlow-semi-condensed-latin-600-normal.woff2) format("woff2")}
:root{--bg:#0a1318;--sheet:#101e25;--ink:#e7f1f4;--ink2:#8ea6af;--rule:#223641;--press:#1a2d37;--head:#0d1a20;--flame:#f2a413;--cool:#38b6d8;--cool-ink:#6cc9e4;--flame-ink:#f4b84f;--ok:#6fd49a;
  --f:"Barlow",system-ui,sans-serif;--fc:"Barlow Semi Condensed","Barlow",system-ui,sans-serif;--r:5px;--rail:84px;--accent:var(--flame);--tint-max:30%;color-scheme:dark}
:root[data-theme=light]{--bg:#e4ebee;--sheet:#f7fafb;--ink:#10252e;--ink2:#4d636c;--rule:#cbd8dd;--press:#dbe6ea;--head:#10252e;--flame-ink:#925400;--cool:#2aa7c9;--cool-ink:#0b6f89;--ok:#1d7a46;--tint-max:34%;color-scheme:light}
html[data-aptint],html[data-apzone]{--ink2:#bcd1d9}
html[data-theme=light][data-aptint],html[data-theme=light][data-apzone]{--ink2:#2f434b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:400 16px/1.5 var(--f)}
html[data-aptint] body{background:color-mix(in srgb,var(--tint) calc(var(--tint-k) * var(--tint-max)),var(--bg))}
a{color:var(--cool-ink)}
:focus-visible{outline:2px solid var(--cool);outline-offset:2px}
.top{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:12px;min-height:60px;padding:calc(env(safe-area-inset-top) + 8px) 16px 8px;background:var(--head);color:#e7f1f4;border-bottom:1px solid var(--rule)}
html[data-apmode] .top{box-shadow:inset 0 -3px 0 var(--accent)}
.top h1{font:600 18px/1 var(--fc);margin:0;flex:1}.top h1 a{color:inherit;text-decoration:none}
.top .sub{font:500 14px var(--fc);color:#b6c8cf}
.top a.docs{color:#b6c8cf;font-size:14px}
.rail{position:fixed;z-index:20;left:0;right:0;bottom:0;display:grid;grid-template-columns:repeat(5,1fr);background:var(--sheet);border-top:1px solid var(--rule);padding-bottom:env(safe-area-inset-bottom)}
.rail a.tab{display:flex;flex-direction:column;align-items:center;gap:2px;min-height:58px;padding:8px 4px 6px;color:var(--ink2);font-size:13px;text-decoration:none;border-top:3px solid transparent}
.rail a.tab:hover{color:var(--ink);background:var(--press)}
.rail svg{width:24px;height:24px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.rail .vnow{display:none}
main{padding:14px 16px calc(84px + env(safe-area-inset-bottom));max-width:860px;margin:0 auto}
h1.page{font:600 28px/1.2 var(--fc);margin:10px 0 6px}
.intro h1{font:600 28px/1.2 var(--fc);margin:10px 0 6px}
.intro h2{font:600 20px/1.2 var(--fc);margin:18px 0 6px}
.intro p,.intro li{color:var(--ink2)}
.jump{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 4px}
.jump a{padding:4px 12px;border:1px solid var(--rule);border-radius:99px;background:var(--sheet);text-decoration:none;font:500 14px var(--fc);color:var(--ink)}
.jump a:hover{border-color:var(--cool-ink)}
.card{background:var(--sheet);border:1px solid var(--rule);border-radius:var(--r);padding:6px 18px 16px;margin:16px 0;scroll-margin-top:72px}
.card h2{display:flex;align-items:baseline;gap:12px;font:600 24px/1.2 var(--fc);margin:12px 0 4px}
.vtag{padding:0 10px;border-radius:99px;background:var(--cool);color:#04202a}
.vdate{font:500 15px var(--fc);color:var(--ink2)}.vdate.unrel{color:var(--flame-ink)}
.card h3{font:600 17px/1.3 var(--fc);margin:18px 0 4px}
.card h4{font:600 15px/1.3 var(--fc);margin:14px 0 2px;color:var(--ink2)}
.card p{margin:6px 0}
ul{margin:4px 0;padding-left:22px}li{margin:3px 0}
code{font:500 14px ui-monospace,Menlo,Consolas,monospace;background:var(--bg);border:1px solid var(--rule);border-radius:3px;padding:0 4px}
.foot{color:var(--ink2);font-size:14px;margin-top:24px}
@media (min-width:900px){
  .rail{top:60px;bottom:0;right:auto;width:var(--rail);grid-template-columns:1fr;grid-auto-rows:72px;align-content:start;border-top:0;border-right:1px solid var(--rule)}
  .rail a.tab{border-top:0;border-left:3px solid transparent;min-height:72px;justify-content:center}
  .rail .vnow{display:block;position:absolute;left:0;right:0;bottom:10px;text-align:center;color:var(--ink);font:600 12px/1.2 var(--fc);text-decoration:none}
  main{margin-left:var(--rail);max-width:none;padding:18px 28px 40px}
  main>*{max-width:860px}
}
@media print{.rail,.top{display:none}main{margin:0;padding:0}}
</style>
<link rel="stylesheet" href="/assets/schemes.css">
</head>
<body>
<header class="top">
  <h1><a href="/">Home comfort</a> <span class="sub">· Changelog</span></h1>
  <a class="docs" href="/docs">Documentation</a>
</header>
@@rail@@
<main>
<div class="intro">@@intro@@</div>
<nav class="jump" aria-label="Versions">@@jump@@</nav>
@@body@@
<p class="foot">The same text is available as <a href="/changelog.md">plain Markdown</a>.</p>
</main>
</body>
</html>
"""


def render_page(md, version, index_html):
    intro_md, rest = _split_intro(md)
    intro, _ = render_body(intro_md)
    body, versions = render_body(rest)
    jump = "".join(f'<a href="#v{v.replace(".", "-")}">v{html.escape(v)}</a>' for v, _ in versions)
    rail = rail_from_index(index_html).replace(
        "</nav>", f'<a class="vnow" href="/changelog" title="You are reading the changelog">v{html.escape(version)}</a></nav>')
    page = PAGE
    for k, v in (("rail", rail), ("intro", intro), ("jump", jump), ("body", body)):
        page = page.replace("@@" + k + "@@", v)
    return page
