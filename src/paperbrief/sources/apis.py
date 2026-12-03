"""Scholarly APIs: bioRxiv/medRxiv, OpenAlex, Crossref (journals, DOI prefixes) and PubMed."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from datetime import date, timedelta

import httpx

from paperbrief import net
from paperbrief.config.schema import Feed
from paperbrief.models import Paper
from paperbrief.sources.common import text

PUBMED_MAX = 9999  # one E-utilities search returns at most this many ids


def _always(feed: Feed, default: bool) -> bool:
    return not (feed.filter if feed.filter is not None else default)


def rxiv(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    server = feed.server or "biorxiv"
    wanted = {c.lower() for c in feed.categories}
    start, end = (since - timedelta(days=feed.overlap_days)).isoformat(), date.today().isoformat()
    out: list[Paper] = []
    cursor, total = 0, 1
    while cursor < total and len(out) < feed.max_items:
        data = net.get(http, f"https://api.biorxiv.org/details/{server}/{start}/{end}/{cursor}").json()
        msg = (data.get("messages") or [{}])[0]
        total = int(msg.get("total", 0) or 0)
        batch = data.get("collection", [])
        if not batch:
            break
        cursor += len(batch)
        for item in batch:
            if str(item.get("version")) != "1" or (wanted and item.get("category", "").lower() not in wanted):
                continue
            out.append(
                Paper(
                    title=text(item.get("title")),
                    url=f"https://doi.org/{item['doi']}",
                    source=feed.name,
                    venue=f"{item.get('server', server)} ({item.get('category', '')})",
                    abstract=text(item.get("abstract")),
                    authors=[a.strip() for a in item.get("authors", "").split(";") if a.strip()],
                    date=item.get("date", ""),
                    doi=item["doi"],
                    fulltext_xml_url=item.get("jatsxml", ""),
                    always_pass=_always(feed, True),
                )
            )
    return out[: feed.max_items]


def _openalex_abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = sorted((i, w) for w, idx in inv.items() for i in idx)
    return " ".join(w for _, w in pos)


def openalex(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    filters = [f"from_publication_date:{(since - timedelta(days=feed.overlap_days)).isoformat()}", *feed.filters]
    params = {"filter": ",".join(filters), "per-page": "200", "sort": "publication_date:desc", "cursor": "*"}
    if feed.query:
        params["search"] = feed.query
    if os.environ.get("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    if net.contact():
        params["mailto"] = net.contact()
    works: list[dict] = []
    while len(works) < feed.max_items:
        data = net.get(http, "https://api.openalex.org/works", params=params).json()
        page = data.get("results", [])
        works += page
        nxt = (data.get("meta") or {}).get("next_cursor")
        if not page or not nxt:
            break
        params["cursor"] = nxt
    out = []
    for w in works[: feed.max_items]:
        loc = (w.get("primary_location") or {}).get("source") or {}
        doi = (w.get("doi") or "").replace("https://doi.org/", "")
        out.append(
            Paper(
                title=text(w.get("title") or w.get("display_name")),
                url=w.get("doi") or w.get("id", ""),
                source=feed.name,
                venue=loc.get("display_name") or "OpenAlex",
                abstract=_openalex_abstract(w.get("abstract_inverted_index")),
                authors=[a["author"]["display_name"] for a in w.get("authorships", []) if a.get("author")],
                date=w.get("publication_date", ""),
                doi=doi,
                pdf_url=(w.get("open_access") or {}).get("oa_url") or "",
                always_pass=_always(feed, True),
            )
        )
    return out


def _crossref_items(http: httpx.Client, path: str, since: date, feed: Feed) -> list[dict]:
    kind = "from-created-date"  # new Crossref records; issue dates can be weeks off
    params = {
        "filter": f"{kind}:{(since - timedelta(days=feed.overlap_days)).isoformat()}",
        "rows": str(min(200, feed.max_items)),
        "sort": "created",
        "order": "desc",
        "cursor": "*",
    }
    if net.contact():
        params["mailto"] = net.contact()
    items: list[dict] = []
    while len(items) < feed.max_items:
        msg = net.get(http, f"https://api.crossref.org/{path}", params=params).json()["message"]
        page = msg.get("items", [])
        items += page
        if not page or not msg.get("next-cursor") or len(page) < int(params["rows"]):
            break
        params["cursor"] = msg["next-cursor"]
    return items[: feed.max_items]


def resolve_issn(http: httpx.Client, name: str) -> tuple[str, str]:
    items = net.get(http, "https://api.crossref.org/journals", params={"query": name, "rows": "1"}).json()["message"][
        "items"
    ]
    if not items or not items[0].get("ISSN"):
        raise ValueError(f"no journal found for '{name}'")
    return items[0]["ISSN"][0], items[0].get("title", name)


def crossref(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    if feed.prefix:
        path, venue = f"prefixes/{feed.prefix}/works", feed.venue or feed.name
    else:
        issn, title = (feed.issn, feed.venue or feed.name) if feed.issn else resolve_issn(http, feed.query or feed.name)
        path, venue = f"journals/{issn}/works", title
    out = []
    for it in _crossref_items(http, path, since, feed):
        parts = (it.get("published") or it.get("issued") or {}).get("date-parts", [[None]])[0]
        out.append(
            Paper(
                title=text((it.get("title") or [""])[0]),
                url=it.get("URL", ""),
                source=feed.name,
                venue=(it.get("container-title") or [venue])[0] or venue,
                abstract=text(it.get("abstract")),
                authors=[f"{a.get('given', '')} {a.get('family', '')}".strip() for a in it.get("author", [])],
                date="-".join(str(x) for x in parts if x),
                doi=it.get("DOI", ""),
                always_pass=_always(feed, False),
            )
        )
    return [p for p in out if p.title]


def pubmed(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    days = max(1, (date.today() - since).days + feed.overlap_days)
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    # NCBI asks every E-utilities client to identify itself with `tool` and, where possible, `email`.
    extra = {"tool": "paperbrief"}
    if net.contact():
        extra["email"] = net.contact()
    if os.environ.get("NCBI_API_KEY"):
        extra["api_key"] = os.environ["NCBI_API_KEY"]
    ids = net.get(
        http,
        f"{base}/esearch.fcgi",
        params={
            "db": "pubmed",
            "term": feed.query or "",
            "reldate": str(days),
            "datetype": "edat",
            "retmax": str(min(feed.max_items, PUBMED_MAX)),
            "retmode": "json",
            **extra,
        },
    ).json()["esearchresult"]["idlist"]
    articles: list[ET.Element] = []
    for start in range(0, len(ids), 200):
        batch = ",".join(ids[start : start + 200])
        root = ET.fromstring(
            net.get(
                http, f"{base}/efetch.fcgi", params={"db": "pubmed", "id": batch, "retmode": "xml", **extra}
            ).content
        )
        articles += list(root.iter("PubmedArticle"))
    out = []
    for art in articles:
        node = art.find(".//ArticleTitle")
        title = "".join(node.itertext()) if node is not None else ""
        abstract = " ".join("".join(a.itertext()) for a in art.iter("AbstractText"))
        doi = next((i.text or "" for i in art.iter("ArticleId") if i.get("IdType") == "doi"), "")
        pmid = art.findtext(".//PMID") or ""
        authors = [f"{a.findtext('ForeName') or ''} {a.findtext('LastName') or ''}".strip() for a in art.iter("Author")]
        out.append(
            Paper(
                title=text(title),
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                source=feed.name,
                venue=art.findtext(".//Journal/Title") or "PubMed",
                abstract=text(abstract),
                authors=authors,
                date=art.findtext(".//PubDate/Year") or "",
                doi=doi,
                always_pass=_always(feed, True),
            )
        )
    return out
