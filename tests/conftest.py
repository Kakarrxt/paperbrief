import os
import socket
from pathlib import Path

import httpx
import pytest

FIX = Path(__file__).parent / "fixtures"

ROUTES = [
    ("example.test/nature.rss", "nature.rss", "application/rss+xml"),
    ("rss.arxiv.org", "arxiv.rss", "application/rss+xml"),
    ("huggingface.co/api/daily_papers", "hf.json", "application/json"),
    ("api.biorxiv.org/details/biorxiv", "biorxiv.json", "application/json"),
    ("api.openalex.org/works", "openalex.json", "application/json"),
    ("api.crossref.org/journals/", "crossref.json", "application/json"),
    ("api.crossref.org/prefixes/", "crossref.json", "application/json"),
    ("esearch.fcgi", "esearch.json", "application/json"),
    ("efetch.fcgi", "efetch.xml", "application/xml"),
]


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "broken.test" in url:
        return httpx.Response(404, text="gone")
    for needle, name, ctype in ROUTES:
        if needle in url:
            return httpx.Response(200, content=(FIX / name).read_bytes(), headers={"content-type": ctype})
    return httpx.Response(404, text="no fixture")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Every HTTP call in tests goes to fixtures; nothing touches the network or sleeps."""
    from paperbrief import net

    def fake_client(timeout: int = 60) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)

    monkeypatch.setattr(net, "client", fake_client)
    monkeypatch.setattr(net, "POLITE_HOSTS", {})
    monkeypatch.setattr(net, "wait_for_network", lambda *a, **k: True)
    monkeypatch.setattr(net, "_ips", lambda host: [])  # no DNS in tests; literal IP addresses are still checked
    monkeypatch.setattr("time.sleep", lambda *_: None)

    def no_network(self, address):
        raise RuntimeError(f"offline tests must not open network connections (tried {address})")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    for key in list(os.environ):
        if key.startswith(("PAPERBRIEF_", "SLACK_", "DISCORD_", "TELEGRAM_")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PAPERBRIEF_NO_KEYRING", "1")
    yield


ALL_FEEDS = """
  feeds:
    - {name: Example RSS, type: rss, url: "https://example.test/nature.rss", skip_url_contains: ["/articles/d4"]}
    - {name: arXiv test, type: arxiv, categories: [cs.CV], filter: true}
    - {name: HF test, type: huggingface, min_upvotes: 10}
    - {name: bioRxiv test, type: rxiv, server: biorxiv, categories: [cancer biology]}
    - {name: OpenAlex test, type: openalex, query: graph neural networks}
    - {name: Crossref test, type: crossref, issn: "1234-5678", venue: Example Oncology}
    - {name: PubMed test, type: pubmed, query: CRISPR}
"""


def write_config(tmp: Path, extra: str = "", feeds: str = ALL_FEEDS, preset: str = "mock") -> Path:
    cfg = f"""
version: 1
profile:
  description: I study tumour microenvironments with AI on tissue images.
interests:
  keywords:
    core: {{weight: 3, terms: [histopathology, tumour, CRISPR, cells, foundation model]}}
sources:
{feeds}
selection: {{min_score: 0, top_picks: 2}}
models: {{preset: {preset}}}
schedule: {{days: [mon, tue, wed, thu, fri, sat, sun]}}
delivery:
  markdown: {{enabled: true, folder: digests}}
  site: {{enabled: true, folder: site, base_url: "https://example.test"}}
{extra}
"""
    path = tmp / "paperbrief.yaml"
    path.write_text(cfg, encoding="utf-8")
    return path


def hold_lock(path):
    """A child process that holds the run lock until killed; returns once it has it."""
    import subprocess
    import sys

    code = (
        "import sys, time; from pathlib import Path; from paperbrief.store import RunLock; "
        "lock = RunLock(Path(sys.argv[1])); lock.__enter__(); print('locked', flush=True); time.sleep(120)"
    )
    child = subprocess.Popen([sys.executable, "-c", code, str(path)], stdout=subprocess.PIPE, text=True)
    assert child.stdout.readline().strip() == "locked"
    return child
