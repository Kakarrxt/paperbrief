"""The paper record that flows through every stage."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

ARXIV_ID = re.compile(r"(\d{4}\.\d{4,5})(v\d+)?")
DOI = re.compile(r"10\.\d{4,9}/[^\s\"'<>?#]+")


def norm_title(title: str) -> str:
    # Unicode-aware; for ASCII titles this gives the same string (and hash) as before.
    return re.sub(r"[\W_]+", " ", title.casefold()).strip()


@dataclass
class Paper:
    title: str
    url: str
    source: str
    venue: str
    abstract: str = ""
    authors: list[str] = field(default_factory=list)
    date: str = ""
    doi: str = ""
    arxiv_id: str = ""
    pdf_url: str = ""
    fulltext_xml_url: str = ""
    always_pass: bool = False
    prefilter_score: float = 0.0
    matched: list[str] = field(default_factory=list)
    score: int = 0
    group: str = "wildcard"
    reason: str = ""
    read_level: str = "abstract only"
    brief: dict = field(default_factory=dict)
    num: int = 0

    @property
    def keys(self) -> list[str]:
        keys = []
        if self.doi:
            keys.append("doi:" + self.doi.lower())
        if self.arxiv_id:
            keys.append("arxiv:" + self.arxiv_id)
        title = norm_title(self.title)
        # A title of one or two words ("Editorial", "Correction") is not an identity: prefer the URL for those.
        if len(title.split()) >= 3:
            keys.append("title:" + hashlib.sha1(title.encode()).hexdigest())
        elif not keys:
            ident = f"url:{self.url}" if self.url else f"title:{title}"
            keys.append(ident.split(":", 1)[0] + ":" + hashlib.sha1(ident.encode()).hexdigest())
        return keys

    @property
    def legacy_keys(self) -> list[str]:
        """The title key 0.1.2 and earlier stored (ASCII-only normalisation), looked up so upgrades do not resend."""
        old = re.sub(r"[^a-z0-9]+", " ", self.title.lower()).strip()
        return ["title:" + hashlib.sha1(old.encode()).hexdigest()] if old else []

    @property
    def link(self) -> str:
        if self.doi:
            return f"https://doi.org/{self.doi}"
        if self.arxiv_id:
            return f"https://arxiv.org/abs/{self.arxiv_id}"
        return web_url(self.url)

    @property
    def pdf_link(self) -> str:
        return web_url(self.pdf_url)


def web_url(url: str) -> str:
    """The URL if it is http(s), else empty: feed text must not become a javascript: or file: link."""
    return url if url.lower().startswith(("https://", "http://")) else ""
