"""The paper record that flows through every stage."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

ARXIV_ID = re.compile(r"(\d{4}\.\d{4,5})(v\d+)?")
DOI = re.compile(r"10\.\d{4,9}/[^\s\"'<>?#]+")


def norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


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
        keys.append("title:" + hashlib.sha1(norm_title(self.title).encode()).hexdigest())
        return keys

    @property
    def link(self) -> str:
        if self.doi:
            return f"https://doi.org/{self.doi}"
        if self.arxiv_id:
            return f"https://arxiv.org/abs/{self.arxiv_id}"
        return self.url
