"""Helpers shared by the source fetchers."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from paperbrief.models import DOI


def text(html: str | None) -> str:
    if not html:
        return ""
    if "<" not in html:
        return " ".join(html.split())
    return " ".join(BeautifulSoup(html, "html.parser").get_text(" ").split())


def doi_from(*values: str) -> str:
    for v in values:
        m = DOI.search(v or "")
        if m:
            return m.group(0).rstrip(".")
    return ""


def nature_doi(link: str) -> str:
    m = re.search(r"nature\.com/articles/(s\d{5}-\d{3}-\d{5}-\w)", link or "")
    return f"10.1038/{m.group(1)}" if m else ""


def authors_from(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        return [n.strip() for n in re.split(r"[;,]", raw) if n.strip()]
    names = [a.get("name", "") for a in raw if isinstance(a, dict) and a.get("name")]
    if len(names) == 1 and "," in names[0]:
        names = [n.strip() for n in names[0].split(",")]
    return names
