"""The best legal text a paper offers: open full text when available, else the abstract."""

from __future__ import annotations

import logging
import os
import re

import httpx
from bs4 import BeautifulSoup

from paperbrief import net
from paperbrief.models import Paper

log = logging.getLogger(__name__)
ABSTRACT_META = ("dc.description", "citation_abstract", "description", "og:description", "twitter:description")
MIN_FULLTEXT_CHARS = 12000


def _paragraphs(soup: BeautifulSoup, root=None) -> str:
    root = root or soup.find("article") or soup.find("main") or soup.body or soup
    return "\n\n".join(t for t in (" ".join(p.get_text(" ").split()) for p in root.find_all("p")) if len(t) > 80)


def landing_abstract(p: Paper, http: httpx.Client) -> str:
    try:
        soup = BeautifulSoup(net.get(http, p.url or p.link, tries=1).text, "html.parser")
    except Exception:
        return ""
    best = ""
    for name in ABSTRACT_META:
        tag = soup.find("meta", attrs={"name": name}) or soup.find("meta", attrs={"property": name})
        content = " ".join(str(tag.get("content") or "").split()) if tag else ""
        best = content if len(content) > len(best) else best
    section = soup.find(id=re.compile(r"^abs", re.I)) or soup.find("section", class_=re.compile("abstract", re.I))
    if section:
        t = " ".join(section.get_text(" ").split())
        best = t if len(t) > len(best) else best
    return best


def _arxiv(aid: str, http: httpx.Client) -> str:
    try:
        r = net.get(http, f"https://arxiv.org/html/{aid}", tries=1)
        text = _paragraphs(BeautifulSoup(r.text, "html.parser"))
        if len(text) > MIN_FULLTEXT_CHARS:
            return text
    except Exception as exc:
        log.debug("no arXiv HTML for %s (%s); trying the PDF", aid, exc)
    try:
        import pymupdf
    except ImportError:
        return ""
    pdf = net.get(http, f"https://arxiv.org/pdf/{aid}", tries=1).content
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return "\n".join(page.get_text() for page in doc)


def _jats(url: str, http: httpx.Client) -> str:
    soup = BeautifulSoup(net.get(http, url, tries=1).text, "html.parser")
    return _paragraphs(soup, soup.find("body"))


def _unpaywall_pdf(doi: str, http: httpx.Client) -> str:
    email = os.environ.get("PAPERBRIEF_CONTACT_EMAIL", "")
    if not email:
        return ""
    data = net.get(http, f"https://api.unpaywall.org/v2/{doi}", params={"email": email}, tries=1).json()
    loc = data.get("best_oa_location") or {}
    return loc.get("url_for_pdf") or loc.get("url") or ""


def _url_text(url: str, http: httpx.Client) -> str:
    r = net.get(http, url, tries=1)
    if "pdf" in r.headers.get("content-type", ""):
        try:
            import pymupdf
        except ImportError:
            return ""
        with pymupdf.open(stream=r.content, filetype="pdf") as doc:
            return "\n".join(page.get_text() for page in doc)
    soup = BeautifulSoup(r.text, "html.parser")
    body = soup.find(class_=re.compile(r"c-article-body|article__body|fulltext-view|article-body", re.I))
    return _paragraphs(soup, body)


def get_text(p: Paper, http: httpx.Client, max_chars: int) -> str:
    attempts = []
    if p.arxiv_id:
        attempts.append(lambda: _arxiv(p.arxiv_id, http))
    if p.fulltext_xml_url:
        attempts.append(lambda: _jats(p.fulltext_xml_url, http))
    if p.pdf_url and not p.arxiv_id:
        attempts.append(lambda: _url_text(p.pdf_url, http))
    if p.doi and not p.arxiv_id:
        attempts.append(lambda: _url_text(p.url or p.link, http))
        attempts.append(lambda: _url_text(_unpaywall_pdf(p.doi, http), http))
    for attempt in attempts:
        try:
            text = attempt()
        except Exception as exc:
            log.debug("full text attempt failed for %s: %s", p.link, exc)
            continue
        if len(text) > MIN_FULLTEXT_CHARS:
            p.read_level = "full text"
            return text[:max_chars]
    p.read_level = "abstract only"
    return p.abstract
