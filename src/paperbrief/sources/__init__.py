"""Fetch every configured feed; one failing feed never stops the run."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx

from paperbrief import net
from paperbrief.config.schema import Feed
from paperbrief.models import Paper
from paperbrief.secrets import scrub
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


PAGED = {"rxiv", "openalex", "crossref", "pubmed"}


def _fetch(feed: Feed, http: httpx.Client, since: date) -> tuple[list[Paper], bool]:
    got = FETCHERS[feed.type](feed, http, since)
    cap = min(feed.max_items, apis.PUBMED_MAX) if feed.type == "pubmed" else feed.max_items
    return [p for p in got if p.title], feed.type in PAGED and len(got) >= cap


def fetch_one(feed: Feed, http: httpx.Client, since: date) -> list[Paper]:
    return _fetch(feed, http, since)[0]


def fetch_all(
    feed_list: list[Feed], since: date | dict[str, date], timeout: int = 60, workers: int = 8
) -> tuple[list[Paper], dict[str, str], list[str]]:
    """Fetch feeds in parallel (per-host limits in `net` still apply). `since` is one date or one per feed name.

    Returns papers in config order, {feed name: error} for failed feeds, and the names of feeds cut at max_items.
    """

    def one(feed: Feed, http: httpx.Client) -> tuple[list[Paper], bool]:
        start = since if isinstance(since, date) else since[feed.name]
        got, capped = _fetch(feed, http, start)
        log.info("feed %-36s %4d items since %s", feed.name, len(got), start.isoformat(), extra={"detail": True})
        return got, capped

    papers: list[Paper] = []
    errors: dict[str, str] = {}
    capped: list[str] = []
    with net.client(timeout) as http, ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(one, f, http) for f in feed_list]
        for feed, fut in zip(feed_list, futures, strict=True):
            try:
                got, cut = fut.result()
            except Exception as exc:
                log.warning("feed %s failed: %s", feed.name, scrub(str(exc)) or type(exc).__name__)
                errors[feed.name] = type(exc).__name__
                continue
            papers.extend(got)
            if cut:
                log.warning("feed %s reached max_items (%d); older items were skipped", feed.name, feed.max_items)
                capped.append(feed.name)
    return papers, errors, capped
