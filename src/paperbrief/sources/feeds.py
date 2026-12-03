"""RSS/Atom journal feeds, arXiv RSS and Hugging Face trending papers."""

from __future__ import annotations

import re
from datetime import date, timedelta

import feedparser
import httpx

from paperbrief import net
from paperbrief.config.schema import Feed
from paperbrief.models import ARXIV_ID, Paper
from paperbrief.sources.common import authors_from, doi_from, nature_doi, text

DAY_PRECISION = re.compile(
    r"\d{4}-\d{2}-\d{2}|\b\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4}|[A-Za-z]{3,9}\.?\s+\d{1,2},\s*\d{4}"
)


def _entry_day(e) -> date | None:
    """The entry's date, only when the feed gives a day. Year-only or month-only dates (JMLR: "2026") give None."""
    raw = e.get("published") or e.get("updated") or ""
    parsed = e.get("published_parsed") or e.get("updated_parsed")
    if not parsed or not DAY_PRECISION.search(raw):
        return None
    return date(*parsed[:3])


def _parse(content: bytes):
    """Parse a feed. A page that is not a feed (a login or bot-check page served with 200) is an error, so the
    feed's checkpoint does not move as if it had worked."""
    parsed = feedparser.parse(content)
    if not parsed.entries and not parsed.get("version"):
        raise ValueError("the answer is not an RSS or Atom feed (the site may have sent a web page)")
    return parsed


def rss(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    parsed = _parse(net.get(http, feed.url or "").content)
    # Entry dates are UTC days and `since` is a local day, and journals list items late: keep an overlap, as the
    # API fetchers do. Papers already seen are dropped later.
    since = since - timedelta(days=feed.overlap_days)
    out = []
    for e in parsed.entries:
        link = e.get("link", "")
        if any(s in link for s in feed.skip_url_contains):
            continue
        day = _entry_day(e)
        if day is not None and day < since:
            continue
        doi = doi_from(e.get("prism_doi", ""), e.get("dc_identifier", ""), e.get("id", ""), link) or nature_doi(link)
        out.append(
            Paper(
                title=text(e.get("title")),
                url=link,
                source=feed.name,
                venue=feed.venue or feed.name,
                abstract=text(e.get("summary")),
                authors=authors_from(e.get("authors")),
                date=(e.get("published") or e.get("updated") or "")[:16],
                doi=doi,
                always_pass=not (feed.filter if feed.filter is not None else False),
            )
        )
    return out


def arxiv(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    url = feed.url or "https://rss.arxiv.org/rss/" + "+".join(feed.categories)
    parsed = _parse(net.get(http, url).content)
    out = []
    for e in parsed.entries:
        if e.get("arxiv_announce_type", "new") not in ("new", "cross"):
            continue
        m = ARXIV_ID.search(e.get("link", ""))
        if not m:
            continue
        aid = m.group(1)
        desc = e.get("summary", "")
        abstract = desc.split("Abstract:", 1)[1] if "Abstract:" in desc else desc
        out.append(
            Paper(
                title=text(e.get("title")),
                url=f"https://arxiv.org/abs/{aid}",
                source=feed.name,
                venue="arXiv " + ", ".join(t.get("term", "") for t in e.get("tags", [])[:3]),
                abstract=text(abstract),
                authors=authors_from(e.get("authors")),
                date=date.today().isoformat(),
                arxiv_id=aid,
                pdf_url=f"https://arxiv.org/pdf/{aid}",
                always_pass=not (feed.filter if feed.filter is not None else True),
            )
        )
    return out


def huggingface(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    items = net.get(http, feed.url or "https://huggingface.co/api/daily_papers").json()
    items = [i for i in items if int(i.get("paper", {}).get("upvotes", 0) or 0) >= feed.min_upvotes]
    items.sort(key=lambda i: int(i["paper"].get("upvotes", 0) or 0), reverse=True)
    out = []
    for i in items[: feed.top]:
        p = i["paper"]
        aid = p["id"]
        out.append(
            Paper(
                title=text(p.get("title")),
                url=f"https://arxiv.org/abs/{aid}",
                source=feed.name,
                venue=f"arXiv (Hugging Face trending, {p.get('upvotes', 0)} upvotes)",
                abstract=text(p.get("summary")),
                authors=[a.get("name", "") for a in p.get("authors", [])],
                date=(p.get("publishedAt") or "")[:10],
                arxiv_id=aid,
                pdf_url=f"https://arxiv.org/pdf/{aid}",
                always_pass=not (feed.filter if feed.filter is not None else False),
            )
        )
    return out
