import time
from datetime import date

import pytest

from paperbrief import net
from paperbrief.config.schema import Feed
from paperbrief.sources import fetch_all, fetch_one
from paperbrief.sources.feeds import _entry_day

# Fixed, so the fixtures (dated 2026-11-30) never fall out of the window.
SINCE = date(2026, 11, 29)


def one(**kw):
    with net.client() as http:
        return fetch_one(Feed(**kw), http, SINCE)


def test_rss_parses_doi_and_skips_news():
    papers = one(name="X", type="rss", url="https://example.test/nature.rss", skip_url_contains=["/articles/d4"])
    assert len(papers) == 1
    p = papers[0]
    assert p.doi == "10.1038/s41586-099-00001-1"
    assert p.always_pass is True
    assert "hospitals" in p.title


def test_arxiv_skips_replacements_and_reads_abstract():
    papers = one(name="A", type="arxiv", categories=["cs.CV"])
    ids = [p.arxiv_id for p in papers]
    assert ids == ["2612.00001", "2612.00003"]
    assert papers[0].abstract.startswith("We train sparse autoencoders")
    assert papers[0].always_pass is False
    assert papers[0].authors == ["Alan Turing", "Grace Hopper"]


def test_huggingface_upvote_floor():
    papers = one(name="H", type="huggingface", min_upvotes=10)
    assert [p.arxiv_id for p in papers] == ["2612.00004"]


def test_biorxiv_category_filter():
    papers = one(name="B", type="rxiv", server="biorxiv", categories=["cancer biology"])
    assert len(papers) == 1 and papers[0].doi.startswith("10.64898/")


def test_openalex_rebuilds_abstract():
    p = one(name="O", type="openalex", query="graph")[0]
    assert p.abstract == "We model cells as graphs."
    assert p.doi == "10.1000/openalex.1"


def test_crossref_journal_and_prefix():
    assert one(name="C", type="crossref", issn="1234-5678")[0].abstract == "We sequence rare tumours."
    assert one(name="P", type="crossref", prefix="10.31234")[0].doi == "10.1000/crossref.1"


def test_pubmed():
    p = one(name="M", type="pubmed", query="CRISPR")[0]
    assert p.doi == "10.1000/pubmed.1" and p.venue == "Example Medicine" and p.authors == ["Jennifer Doudna"]


def test_broken_feed_is_isolated():
    feeds = [
        Feed(name="bad", type="rss", url="https://broken.test/feed"),
        Feed(name="ok", type="rss", url="https://example.test/nature.rss", skip_url_contains=["/articles/d4"]),
    ]
    papers, errors, capped = fetch_all(feeds, SINCE)
    assert len(papers) == 1 and errors == {"bad": "HTTPStatusError"} and capped == []


def test_rss_entry_day_needs_a_day():
    parsed = time.strptime("2026-01-01", "%Y-%m-%d")
    assert _entry_day(
        {"published": "Wed, 03 Dec 2026 10:00:00 GMT", "published_parsed": time.strptime("2026-12-03", "%Y-%m-%d")}
    ) == date(2026, 12, 3)
    assert _entry_day(
        {"updated": "2026-11-30T08:00:00Z", "updated_parsed": time.strptime("2026-11-30", "%Y-%m-%d")}
    ) == date(2026, 11, 30)
    assert _entry_day({"published": "2026", "published_parsed": parsed}) is None
    assert _entry_day({"published": "Dec 2026", "published_parsed": parsed}) is None
    assert _entry_day({}) is None


def test_rss_drops_entries_before_since_minus_overlap():
    feed = Feed(name="X", type="rss", url="https://example.test/nature.rss", skip_url_contains=["/articles/d4"])
    with net.client() as http:
        # The fixture is dated 2026-11-30: one day before `since` is inside the default 1-day overlap (an item
        # posted late on the UTC day before a UTC+8 morning run), two days is not.
        assert fetch_one(feed, http, date(2026, 12, 1)) != []
        assert fetch_one(feed, http, date(2026, 12, 2)) == []
        assert fetch_one(feed.model_copy(update={"overlap_days": 0}), http, date(2026, 12, 1)) == []


def test_dead_host_fails_without_retries(monkeypatch):
    import httpx

    calls = []

    def refuse(request):
        calls.append(request.url)
        raise httpx.ConnectError("name not known", request=request)

    monkeypatch.setattr(net, "_resolves", lambda host: False)
    with httpx.Client(transport=httpx.MockTransport(refuse)) as http, pytest.raises(httpx.ConnectError):
        net.get(http, "https://dead.invalid/feed")
    assert len(calls) == 1


def test_transient_error_is_retried(monkeypatch):
    import httpx

    calls = []

    def flaky(request):
        calls.append(request.url)
        if len(calls) < 3:
            raise httpx.ConnectError("reset", request=request)
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(net, "_resolves", lambda host: True)
    with httpx.Client(transport=httpx.MockTransport(flaky)) as http:
        assert net.get(http, "https://live.test/feed").text == "ok"
    assert len(calls) == 3
