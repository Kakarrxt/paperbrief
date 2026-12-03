"""Fetch every configured feed; one failing feed never stops the run."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date

import httpx

from paperbrief import net
from paperbrief.config.schema import Feed
from paperbrief.models import Paper
from paperbrief.sources import apis, feeds

log = logging.getLogger(__name__)

FETCHERS: dict[str, Callable[[Feed, httpx.Client, date], list[Paper]]] = {
    "rss": feeds.rss,
    "arxiv": feeds.arxiv,
    "huggingface": feeds.huggingface,
    "rxiv": apis.rxiv,
    "openalex": apis.openalex,
    "crossref": apis.crossref,
    "pubmed": apis.pubmed,
}


def fetch_one(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    return [p for p in FETCHERS[feed.type](feed, http, since) if p.title]


def fetch_all(feed_list: list[Feed], since: date, timeout: int = 60) -> tuple[list[Paper], list[str]]:
    papers, errors = [], []
    with net.client(timeout) as http:
        for feed in feed_list:
            try:
                got = fetch_one(feed, http, since)
                log.info("feed %-36s %4d items", feed.name, len(got))
                papers.extend(got)
            except Exception as exc:
                log.warning("feed %s failed: %s", feed.name, exc)
                errors.append(f"{feed.name}: {type(exc).__name__}")
    return papers, errors
