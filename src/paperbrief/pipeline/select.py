"""Dedupe and the keyword/author prefilter (no AI)."""

from __future__ import annotations

import re
from functools import cache

from paperbrief.config.schema import Interests
from paperbrief.models import Paper


def dedupe(papers: list[Paper]) -> list[Paper]:
    seen, out = set(), []
    for p in sorted(papers, key=lambda p: p.always_pass, reverse=True):
        if any(k in seen for k in p.keys):
            continue
        seen.update(p.keys)
        out.append(p)
    return out


@cache
def _pattern(term: str) -> re.Pattern:
    # Short all-caps acronyms (WSI, TME, GWAS) match case-sensitively so they do not hit ordinary words.
    flags = 0 if (term.isupper() and len(term) <= 5) else re.IGNORECASE
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", flags)


def _name_key(name: str) -> tuple[str, str]:
    name = name.strip().lower()
    if "," in name:
        surname, rest = name.split(",", 1)
        return surname.strip(), rest.strip()[:1]
    parts = name.replace(".", " ").split()
    return (parts[-1], parts[0][:1]) if parts else ("", "")


def score(p: Paper, it: Interests) -> None:
    total, matched = 0.0, []
    for spec in it.keywords.values():
        for term in spec.terms:
            pat = _pattern(term)
            hit = it.title_weight if pat.search(p.title) else (1.0 if pat.search(p.abstract) else 0.0)
            if hit:
                total += spec.weight * hit
                matched.append(term)
    for term in it.exclude:
        if _pattern(term).search(p.title):
            total -= it.exclude_penalty
    wanted = {_name_key(n) for n in it.authors}
    if wanted and any(_name_key(a) in wanted for a in p.authors):
        total += it.author_boost
        matched.append("followed author")
    p.prefilter_score = total
    p.matched = sorted(set(matched))


def split(papers: list[Paper], it: Interests) -> tuple[list[Paper], list[Paper]]:
    """(candidates for the AI, papers that passed the filter but did not fit under max_candidates)."""
    for p in papers:
        score(p, it)
    no_keywords = not any(t.terms for t in it.keywords.values()) and not it.authors
    keep = [p for p in papers if p.always_pass or no_keywords or p.prefilter_score >= it.min_keyword_score]
    # always_pass only lifts a feed over the keyword floor; keyword matches still rank first.
    keep.sort(key=lambda p: (p.prefilter_score, p.always_pass), reverse=True)
    return keep[: it.max_candidates], keep[it.max_candidates :]


def prefilter(papers: list[Paper], it: Interests) -> list[Paper]:
    return split(papers, it)[0]
