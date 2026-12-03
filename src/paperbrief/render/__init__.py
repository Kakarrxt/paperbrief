"""Render a digest as email HTML, plain text, Markdown, chat text, a static site page and RSS."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from paperbrief.models import Paper

TEMPLATES = Path(__file__).resolve().parent / "templates"
SECTIONS = [
    ("top", "Top picks", "#c2410c"),
    ("your-field", "Your field", "#4338ca"),
    ("methods-from-elsewhere", "Methods from other fields", "#0e7490"),
    ("adjacent-fields", "Adjacent fields", "#15803d"),
    ("reviews-and-perspectives", "Reviews and perspectives", "#7c3aed"),
    ("wildcard", "Wildcards", "#6b7280"),
]
FIELD_LABELS = [
    ("plain_summary", "In plain words"),
    ("why_for_you", "Why it matters to you"),
    ("why_in_general", "Why it matters in general"),
    ("key_findings", "Key findings"),
    ("novelty", "What is new"),
    ("how_they_did_it", "How they did it"),
    ("limits", "Limits"),
    ("ideas_to_borrow", "Ideas to borrow"),
]

_html = Environment(
    loader=FileSystemLoader(TEMPLATES),
    autoescape=select_autoescape(["html", "j2", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
)
MD_ESCAPE = str.maketrans(
    {
        "\\": "\\\\",
        "`": r"\`",
        "*": r"\*",
        "_": r"\_",
        "#": r"\#",
        "[": r"\[",
        "]": r"\]",
        "<": "&lt;",
        ">": "&gt;",
        "\n": " ",
        "\r": " ",
    }
)
LIST_START = re.compile(r"^(\s*)([-+]|\d+)([.)]?)(\s)")


def _md_text(value):
    """Feed and model text in Markdown: no HTML, no link syntax, no line that could start a heading or list."""
    if isinstance(value, Markup):
        return value
    if not isinstance(value, str):
        value = str(value)
    text = value.translate(MD_ESCAPE)
    # A value can start a line in the template: keep "- x", "+ x" or "1. x" from becoming a list.
    m = LIST_START.match(text)
    if m and (m.group(2) in "-+" or m.group(3)):
        mark = m.group(3) or m.group(2)
        head = m.group(2) if m.group(3) else ""
        return m.group(1) + head + "\\" + mark + m.group(4) + text[m.end() :]
    return text


def _md_url(url: str) -> Markup:
    return Markup(quote(url or "", safe=":/?#[]=&%~+@!$,;*'"))


_md = Environment(
    loader=FileSystemLoader(TEMPLATES), autoescape=False, trim_blocks=True, lstrip_blocks=True, finalize=_md_text
)
_md.filters["url"] = _md_url


def context(
    papers: list[Paper],
    title: str,
    stats: dict,
    notes: list[str],
    top_n: int,
    glance: dict | None,
    day: date | None = None,
    save_boxes: bool = True,
) -> dict:
    day = day or date.today()
    ordered = sorted(papers, key=lambda p: (p.score, p.prefilter_score), reverse=True)
    top, rest = ordered[:top_n], ordered[top_n:]
    sections: list[dict[str, Any]] = []
    for key, name, colour in SECTIONS:
        ps = top if key == "top" else [p for p in rest if p.group == key]
        if ps:
            sections.append({"key": key, "name": name, "colour": colour, "papers": ps})
    n = 0
    for sec in sections:
        for p in sec["papers"]:
            n += 1
            p.num = n
    return {
        "day": day.isoformat(),
        "day_long": f"{day:%A %d %B %Y}",
        "title": title,
        "sections": sections,
        "count": len(papers),
        "stats": stats,
        "notes": notes,
        "glance": glance or {},
        "fields": FIELD_LABELS,
        "save_boxes": save_boxes,
        "site": False,
    }


def email_html(ctx: dict) -> str:
    return _html.get_template("email.html.j2").render(**ctx)


def site_html(ctx: dict) -> str:
    return _html.get_template("email.html.j2").render(**{**ctx, "site": True})


def markdown(ctx: dict) -> str:
    return _md.get_template("digest.md.j2").render(**ctx)


def text(ctx: dict) -> str:
    lines = [f"{ctx['title']} · {ctx['day_long']} · {ctx['count']} papers", ""]
    lines += [f"- {t}" for t in ctx["glance"].get("themes", [])]
    for sec in ctx["sections"]:
        lines += ["", sec["name"].upper(), ""]
        for p in sec["papers"]:
            lines += [
                f"{p.num}. {p.title}",
                f"   {p.venue} · {p.read_level}",
                f"   {p.brief.get('one_line', p.reason)}",
                f"   {p.link}",
                "",
            ]
    if ctx["notes"]:
        lines += ["Notes: " + "; ".join(ctx["notes"])]
    return "\n".join(lines)


def chat(ctx: dict, limit: int = 15) -> str:
    """Short text for Slack, Discord and Telegram."""
    lines = [f"{ctx['title']} · {ctx['day_long']} · {ctx['count']} papers"]
    lines += [f"• {t}" for t in ctx["glance"].get("themes", [])]
    shown = 0
    for sec in ctx["sections"]:
        lines.append(f"\n{sec['name']}")
        for p in sec["papers"]:
            if shown >= limit:
                break
            lines.append(f"{p.num}. {p.title}\n   {p.brief.get('one_line', p.reason)}\n   {p.link}")
            shown += 1
    if ctx["count"] > shown:
        lines.append(f"\n…and {ctx['count'] - shown} more in the full digest.")
    return "\n".join(lines)


def rss(items: list[dict], title: str, base_url: str) -> str:
    return _html.get_template("feed.xml.j2").render(items=items, title=title, base_url=base_url.rstrip("/"))
