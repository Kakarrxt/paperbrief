"""Turn a DOI, an arXiv ID or `title:<words>` into a Paper."""

from __future__ import annotations

import re

import httpx
from bs4 import BeautifulSoup

from paperbrief import net
from paperbrief.models import ARXIV_ID, Paper
from paperbrief.pipeline.fulltext import landing_abstract
from paperbrief.sources.common import text


def resolve(ident: str, http: httpx.Client) -> Paper:
    ident = ident.strip()
    if ident.lower().startswith("title:"):
        items = net.get(
            http, "https://api.crossref.org/works", params={"query.bibliographic": ident[6:], "rows": "1"}
        ).json()["message"]["items"]
        if not items:
            raise ValueError(f"no match for {ident}")
        ident = items[0]["DOI"]
    bare = ident.removeprefix("arXiv:").removeprefix("arxiv:")
    m = ARXIV_ID.fullmatch(bare) or (ARXIV_ID.search(ident) if "arxiv.org" in ident else None)
    if m:
        aid = m.group(1)
        soup = BeautifulSoup(net.get(http, f"https://arxiv.org/abs/{aid}").text, "html.parser")

        def meta(name: str) -> list[str]:
            return [" ".join(str(t.get("content") or "").split()) for t in soup.find_all("meta", attrs={"name": name})]

        return Paper(
            title=(meta("citation_title") or [aid])[0],
            url=f"https://arxiv.org/abs/{aid}",
            source="added",
            venue="arXiv",
            abstract=(meta("citation_abstract") or [""])[0],
            authors=meta("citation_author"),
            date=(meta("citation_date") or [""])[0].replace("/", "-"),
            arxiv_id=aid,
            pdf_url=f"https://arxiv.org/pdf/{aid}",
        )
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", ident)
    if doi.startswith(("10.1101/", "10.64898/")):
        for server in ("biorxiv", "medrxiv"):
            coll = net.get(http, f"https://api.biorxiv.org/details/{server}/{doi}").json().get("collection") or []
            if coll:
                it = coll[-1]
                return Paper(
                    title=text(it["title"]),
                    url=f"https://doi.org/{doi}",
                    source="added",
                    venue=it.get("server", server),
                    abstract=text(it.get("abstract")),
                    authors=it.get("authors", "").split("; "),
                    date=it.get("date", ""),
                    doi=doi,
                    fulltext_xml_url=it.get("jatsxml", ""),
                )
    msg = net.get(http, f"https://api.crossref.org/works/{doi}").json()["message"]
    parts = (msg.get("published") or msg.get("issued") or {}).get("date-parts", [[None]])[0]
    p = Paper(
        title=text((msg.get("title") or [doi])[0]),
        url=msg.get("URL", f"https://doi.org/{doi}"),
        source="added",
        venue=(msg.get("container-title") or [msg.get("publisher", "")])[0],
        abstract=text(msg.get("abstract")),
        authors=[f"{a.get('given', '')} {a.get('family', '')}".strip() for a in msg.get("author", [])],
        date="-".join(str(x) for x in parts if x),
        doi=doi,
    )
    if len(p.abstract) < 300:
        p.abstract = landing_abstract(p, http) or p.abstract
    return p
