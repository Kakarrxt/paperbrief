import os
import shutil
from pathlib import Path

import pytest

from paperbrief.config import loader

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("example", sorted((ROOT / "examples").glob("paperbrief.*.yaml")), ids=lambda p: p.name)
def test_examples_load(example, tmp_path):
    shutil.copy(example, tmp_path / "paperbrief.yaml")
    field = example.name.removeprefix("paperbrief.").removesuffix(".yaml")
    shutil.copy(ROOT / "examples" / f"profile-{field}.md", tmp_path / f"profile-{field}.md")
    st = loader.load(str(tmp_path / "paperbrief.yaml"))
    assert st.feeds and st.profile_text and st.stages["brief"].provider != "none"
    assert any(t.terms for t in st.config.interests.keywords.values())


live = pytest.mark.skipif(not os.environ.get("PAPERBRIEF_LIVE"), reason="set PAPERBRIEF_LIVE=1 for live tests")
SCHEMA = {"type": "object", "properties": {"ok": {"type": "string"}}, "required": ["ok"]}


@pytest.fixture
def online(monkeypatch):
    """Undo the offline fixture for live tests."""
    import importlib

    from paperbrief import net

    importlib.reload(net)
    monkeypatch.undo()
    yield


@live
@pytest.mark.live
@pytest.mark.parametrize("provider,model", [("claude-cli", "claude-haiku-5-5"), ("codex-cli", "gpt-6.2-sol")])
def test_live_cli_engine(provider, model, online):
    from paperbrief.config.schema import Stage
    from paperbrief.llm.core import Ledger, ask

    if not shutil.which(provider.split("-")[0]):
        pytest.skip(f"{provider} not installed")
    ledger = Ledger()
    out = ask(
        Stage(provider=provider, model=model, effort="low", timeout=240),
        ledger,
        "Answer with JSON.",
        'Return {"ok": "yes"}',
        SCHEMA,
        "live",
    )
    assert out.get("ok") == "yes"
    assert ledger.usage[provider]["calls"] == 1


@live
@pytest.mark.live
def test_live_feeds_arxiv_and_crossref(online):
    from datetime import date, timedelta

    from paperbrief import net
    from paperbrief.config.schema import Feed
    from paperbrief.sources import fetch_one

    with net.client() as http:
        assert fetch_one(Feed(name="arXiv", type="arxiv", categories=["cs.LG"]), http, date.today()) is not None
        got = fetch_one(Feed(name="AER", type="crossref", issn="0002-8282"), http, date.today() - timedelta(days=30))
        assert got and got[0].doi
