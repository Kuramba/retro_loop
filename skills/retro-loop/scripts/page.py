"""Write the report as one HTML file that needs nothing else: no scripts, no fonts, no network.

Quotes come from logs, which may hold any text. So all text goes through `inline` or `block`: redacted, then escaped.
Redacting the finished page instead could cut into its tags.
"""
from __future__ import annotations

import re
from html import escape

from privacy import redact

STYLE = """
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--text:#1c2330;--soft:#5b6575;--line:#dfe3ea;--code:#eef1f5;--link:#2458c5;
--high:#b3261e;--high-bg:#fdecea;--medium:#8a5300;--medium-bg:#fff3dc;--low:#46566e;--low-bg:#e9eef5}
@media(prefers-color-scheme:dark){:root{--bg:#12151b;--card:#1b2029;--text:#e6e9ef;--soft:#a0a9b8;--line:#303846;--code:#262d39;--link:#8ab0ff;
--high:#ffb4ab;--high-bg:#4a1c19;--medium:#ffcf85;--medium-bg:#443010;--low:#b9c7dc;--low-bg:#2a3444}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.55 system-ui,sans-serif;overflow-wrap:anywhere}
main{max-width:920px;margin:0 auto;padding:40px 20px}
h1{font-size:30px;line-height:1.2;margin:0 0 20px}h2{font-size:21px;margin:44px 0 14px}h3{font-size:18px;line-height:1.35;margin:0 0 10px}
p{margin:0 0 12px}a{color:var(--link)}
code,pre{font:13.5px/1.5 ui-monospace,Menlo,monospace;background:var(--code);border-radius:5px}
code{padding:1px 5px}pre{padding:12px;white-space:pre-wrap;margin:8px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px;margin:0 0 16px}
.sources{border:2px solid var(--link)}.sources h2{margin:0 0 12px}
.notice{background:var(--medium-bg);color:var(--medium);border-radius:10px;padding:14px 18px;margin:0 0 16px}
dl{display:grid;grid-template-columns:150px 1fr;gap:8px 18px;margin:0}dt{color:var(--soft)}dd{margin:0}
.wide{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:15px;overflow-wrap:normal}
th,td{text-align:left;vertical-align:top;padding:9px 12px 9px 0;border-bottom:1px solid var(--line)}th{color:var(--soft);font-weight:600}
.pill{display:inline-block;border-radius:99px;padding:1px 10px;font-size:13px;font-weight:600;white-space:nowrap}
.high{color:var(--high);background:var(--high-bg)}.medium{color:var(--medium);background:var(--medium-bg)}.low{color:var(--low);background:var(--low-bg)}
.meta{color:var(--soft);font-size:14px}.counts{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 16px}
.quotes{margin:14px 0 0;padding:0;list-style:none;font-size:14.5px}.quotes li{border-left:3px solid var(--line);padding:2px 0 2px 12px;margin:0 0 10px}
.quotes span{color:var(--soft);display:block}
footer{margin-top:44px;padding-top:18px;border-top:1px solid var(--line)}
@media(max-width:600px){dl{grid-template-columns:1fr;gap:2px}dd{margin-bottom:10px}}
@media print{body{background:none}.card{break-inside:avoid}}
"""


def inline(text: str) -> str:
    """Safe HTML for a text that may hold `code` and **bold**."""
    parts = re.split(r"`([^`\n]+)`", redact(text))
    return "".join(f"<code>{escape(part)}</code>" if n % 2 else re.sub(r"\*\*(\S(?:[^*]*\S)?)\*\*", r"<strong>\1</strong>", escape(part))
                   for n, part in enumerate(parts))


def block(text: str) -> str:
    """Like `inline`, for a text that may also hold line breaks and fenced code."""
    parts = re.split(r"(?m)^[ \t]*```[^\n]*\n(.*?)\n[ \t]*```[ \t]*$", redact(text), flags=re.S)
    return "".join(f"<pre>{escape(part)}</pre>" if n % 2 else inline(part.strip()).replace("\n", "<br>") for n, part in enumerate(parts))


def pill(level: str, text: str = "") -> str:
    return f'<span class="pill {level}">{escape(text or level)}</span>'


def definitions(rows: list[tuple[str, str]]) -> str:
    return "<dl>" + "".join(f"<dt>{inline(label)}</dt><dd>{block(text)}</dd>" for label, text in rows) + "</dl>"


def table(head: list[str], rows: list[list[str]]) -> str:
    """`rows` hold HTML."""
    cells = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="wide"><table><tr>{"".join(f"<th>{escape(h)}</th>" for h in head)}</tr>{cells}</table></div>'


def overview(r) -> str:
    if not r.findings:
        return "<h2>Overview</h2><p>No problems found.</p>"
    counts = [(level, sum(f["severity"] == level for f in r.findings)) for level in ("high", "medium", "low")]
    rows = [[f'<a href="#{r.ids[f["id"]]}">{r.ids[f["id"]]}</a>', inline(f["title"]), escape(r.category(f)), pill(f["severity"]),
             str(r.sessions(f) or "-"), escape(r.found_in(f))] for f in r.findings]
    return ('<h2>Overview</h2><div class="counts">' + "".join(pill(level, f"{n} {level}") for level, n in counts if n) + "</div>"
            + table(["", "Problem", "Category", "Severity", "Sessions", "Found in"], rows))


def finding(r, f: dict) -> str:
    details = [("Cause", r.text(f["root_cause"]))] if f["severity"] != "low" else []
    details.append(("Fix", r.text(f["fix"])))
    if f.get("places"):
        details.append(("Change it in", r.places(f)))
    quotes, more = r.references(f)
    items = [f"<li>“{inline(quote)}”<span>{inline(place)}</span></li>" for place, quote in quotes]
    items += [f"<li><span>Also in {inline(place)}</span></li>" for place in more]
    return (f'<article class="card" id="{r.ids[f["id"]]}"><h3>{r.ids[f["id"]]}. {inline(f["title"])}</h3>'
            f'<p class="meta">{pill(f["severity"])} {escape(r.strength(f))}</p><p>{block(r.text(f["impact"]))}</p>'
            f'{definitions(details)}<ul class="quotes">{"".join(items)}</ul></article>')


def closing(r) -> str:
    out = ""
    for title, tag, items in (("Checked, no action needed", "ul", r.report.get("not_findings")), ("Decisions for you", "ol", r.report.get("questions"))):
        if items:
            out += f"<h2>{title}</h2><{tag}>" + "".join(f"<li>{block(r.text(x))}</li>" for x in items) + f"</{tag}>"
    rows = [[inline(cell) for cell in row] for row in r.checkpoints()]
    return out + f"<h2>Coverage</h2><p>{block(r.text(r.report.get('coverage', '')))}</p><p>{escape(r.checked)}</p>" + table(
        ["Checkpoint", "Result", "Reviewed"], rows)


def page(r) -> str:
    """The whole page. `r` is the Renderer in report.py, so both versions show the same data."""
    title = redact(r.title)
    notices = "".join(f'<p class="notice"><strong>{inline(first)}.</strong> {inline(rest)}</p>' for first, rest in r.warnings())
    groups = "".join(f"<h2>{n}. {escape(name)}</h2>" + "".join(finding(r, f) for f in group) for n, (name, group) in enumerate(r.groups(), 1))
    sources = [(label, text.replace("`, `", "`\n`").replace(", from `", ", from\n`")) for label, text in r.collected_from()]  # one per line
    link = escape(r.final.as_uri())
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{escape(title)}</title><style>{STYLE}</style></head><body><main>
<h1>{escape(title)}</h1>{notices}
<section class="card sources"><h2>Where the data came from</h2>{definitions(sources)}</section>
<p>{block(r.text(r.report.get("summary", "")))}</p>
{overview(r)}{groups}{closing(r)}
<footer><p>Final review file: <a href="{link}">{escape(str(r.final))}</a></p>
<p class="meta">Text version: <a href="report.md">report.md</a></p></footer>
</main></body></html>
"""
