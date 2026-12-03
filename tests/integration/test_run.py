import json
from datetime import date

from paperbrief import deliver
from paperbrief.cli import main
from paperbrief.config import loader
from paperbrief.pipeline import run as runner
from paperbrief.store import Store
from tests.conftest import write_config


def load(tmp_path, **kw):
    st = loader.load(str(write_config(tmp_path, **kw)))
    runner.setup_logging(st)
    return st


def test_full_run_with_mock_engine(tmp_path):
    st = load(tmp_path)
    assert runner.run(st, force=True) == 0
    md = next((tmp_path / "digests").glob("*.md")).read_text()
    assert "## Top picks" in md and "Mock plain summary" in md
    assert (tmp_path / "site" / "index.html").exists()
    feed = (tmp_path / "site" / "feed.xml").read_text()
    assert "https://example.test/" in feed
    assert (st.data_dir / "out" / f"{date.today().isoformat()}.html").exists()
    traces = list((st.data_dir / "logs" / "trace").glob("*/*.json"))
    assert any("rank" in t.name for t in traces) and any("brief" in t.name for t in traces)
    store = Store(st.data_dir / "state" / "seen.sqlite")
    assert store.get("last_success") == date.today().isoformat() and store.count() >= 6


def test_second_run_sends_nothing_new(tmp_path):
    st = load(tmp_path)
    assert runner.run(st, force=True) == 0
    before = len(list((tmp_path / "digests").glob("*.md")))
    assert runner.run(st, force=True) == 0
    assert len(list((tmp_path / "digests").glob("*.md"))) == before


def test_dry_run_remembers_nothing(tmp_path):
    st = load(tmp_path)
    assert runner.run(st, dry_run=True, force=True) == 0
    assert Store(st.data_dir / "state" / "seen.sqlite").get("last_success") is None


def test_not_a_scheduled_day(tmp_path):
    st = load(tmp_path)
    st.config.schedule.days = []
    assert runner.run(st) == 0
    assert not (tmp_path / "digests").exists()


def test_failing_feed_still_delivers(tmp_path):
    feeds = (
        '  feeds:\n    - {name: Bad, type: rss, url: "https://broken.test/x"}\n'
        '    - {name: Good, type: rss, url: "https://example.test/nature.rss", skip_url_contains: ["/articles/d4"]}'
    )
    st = load(tmp_path, feeds=feeds)
    assert runner.run(st, force=True, since=date(2026, 11, 29)) == 0
    md = next((tmp_path / "digests").glob("*.md")).read_text()
    assert "feed failed: Bad" in md and "10.1038/s41586-099-00001-1" in md


def test_budget_cap_still_delivers(tmp_path):
    st = load(tmp_path, extra="budget: {max_calls: 2}")
    assert runner.run(st, force=True) == 0
    md = next((tmp_path / "digests").glob("*.md")).read_text()
    assert "The AI brief failed" in md


def test_lock_blocks_overlap(tmp_path):
    st = load(tmp_path)
    import subprocess
    import sys

    owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "paperbrief", "run"])
    try:
        (st.dir("state") / "run.lock").write_text(str(owner.pid))
        assert runner.run(st, force=True) == 4
    finally:
        owner.kill()
        owner.wait()


def test_lock_held_by_an_unrelated_process_is_replaced(tmp_path):
    import subprocess
    import sys

    st = load(tmp_path)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (st.dir("state") / "run.lock").write_text(str(other.pid))
        assert runner.run(st, force=True) == 0
    finally:
        other.kill()
        other.wait()


def test_lock_of_a_dead_process_is_replaced(tmp_path):
    import subprocess
    import sys

    dead = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    st = load(tmp_path)
    (st.dir("state") / "run.lock").write_text(dead.stdout.strip())
    assert runner.run(st, force=True) == 0
    assert not (st.dir("state") / "run.lock").exists()


def test_delivery_failure_is_not_marked_seen(tmp_path, monkeypatch):
    st = load(tmp_path)
    st.config.delivery.email.enabled = True
    st.config.delivery.email.sender = "a@example.com"
    st.config.delivery.email.to = ["b@example.com"]
    sent = []
    monkeypatch.setattr(
        deliver, "send_email", lambda *a, **k: (_ for _ in ()).throw(deliver.DeliveryError("smtp down"))
    )
    monkeypatch.setattr(deliver, "send_chat", lambda st, body: sent.append(body) or [])
    assert runner.run(st, force=True) == 1
    assert Store(st.data_dir / "state" / "seen.sqlite").get("last_success") is None


def test_cli_init_non_interactive_then_preview(tmp_path, capsys):
    try:
        main(["init", "--dir", str(tmp_path), "--non-interactive", "--preset", "mock", "--packs", "ml"])
    except SystemExit as e:
        assert e.code == 0
    cfg = (tmp_path / "paperbrief.yaml").read_text()
    assert "preset: mock" in cfg and '["ml"]' in cfg
    assert (tmp_path / ".env").exists() and (tmp_path / ".gitignore").read_text().startswith(".env")
    st = loader.load(str(tmp_path / "paperbrief.yaml"))
    assert st.stages["rank"].provider == "mock" and len(st.feeds) == 5


def test_cli_config_and_cost(tmp_path, capsys):
    path = write_config(tmp_path)
    for argv in (
        ["config", "--config", str(path)],
        ["cost", "--config", str(path)],
        ["schedule", "show", "--config", str(path)],
    ):
        try:
            main(argv)
        except SystemExit as e:
            assert e.code == 0
    out = capsys.readouterr().out
    assert "rank" in out and "tokens" in out


def test_add_command(tmp_path, monkeypatch):
    from paperbrief.models import Paper
    from paperbrief.sources import resolve as res

    monkeypatch.setattr(
        res, "resolve", lambda i, http: Paper(title=f"Added {i}", url="u", source="added", venue="v", doi=f"10.9/{i}")
    )
    path = write_config(tmp_path)
    monkeypatch.setattr("paperbrief.sources.resolve.resolve", res.resolve)
    try:
        main(["add", "--config", str(path), "--dry-run", "a1", "a2"])
    except SystemExit as e:
        assert e.code == 0
    page = next((tmp_path / "paperbrief-data" / "out").glob("* added.html")).read_text()
    assert "Added a1" in page and "Added a2" in page
    assert not (tmp_path / "digests").exists()


def test_site_index_keeps_history(tmp_path):
    st = load(tmp_path)
    runner.run(st, force=True)
    items = json.loads((tmp_path / "site" / "digests.json").read_text())
    assert items[0]["file"].endswith(".html")


def test_papers_over_the_cap_stay_unseen(tmp_path):
    st = load(tmp_path)
    st.config.interests.max_candidates = 1
    assert runner.run(st, force=True) == 0
    store = Store(st.data_dir / "state" / "seen.sqlite")
    first = store.count()
    st.config.interests.max_candidates = 300
    assert runner.run(st, force=True) == 0
    assert store.count() > first


def run_cli(argv):
    try:
        main(argv)
    except SystemExit as e:
        return e.code
    return 0


def test_init_without_input_exits_cleanly(tmp_path, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    code = run_cli(["init", "--dir", str(tmp_path)])
    assert isinstance(code, str) and "--non-interactive" in code
    assert not (tmp_path / "paperbrief.yaml").exists()


def test_init_rejects_unknown_pack(tmp_path):
    code = run_cli(["init", "--dir", str(tmp_path), "--non-interactive", "--packs", "ml,nope"])
    assert isinstance(code, str) and "Unknown pack(s): nope" in code
    assert not (tmp_path / "paperbrief.yaml").exists()


def test_models_for_cli_provider(capsys):
    assert run_cli(["models", "claude-cli"]) == 0
    out = capsys.readouterr().out
    assert "claude-" in out and "pip install" not in out


def test_preview_message_matches_what_was_written(tmp_path, capsys):
    path = write_config(tmp_path)
    assert run_cli(["preview", "--config", str(path)]) == 0
    assert "Preview written (nothing sent):" in capsys.readouterr().out
    (tmp_path / "empty").mkdir()
    empty = write_config(tmp_path / "empty", feeds="  feeds:\n    - {name: HF, type: huggingface, min_upvotes: 100000}")
    assert run_cli(["preview", "--config", str(empty)]) == 0
    assert "No preview today" in capsys.readouterr().out


def test_add_keeps_the_daily_preview_and_site(tmp_path, monkeypatch):
    from paperbrief.models import Paper

    monkeypatch.setattr(
        "paperbrief.sources.resolve.resolve",
        lambda i, http: Paper(title=f"Added {i}", url="u", source="added", venue="v", doi=f"10.9/{i}"),
    )
    st = load(tmp_path)
    assert runner.run(st, force=True) == 0
    day = date.today().isoformat()
    daily = (st.data_dir / "out" / f"{day}.html").read_text()
    site = (tmp_path / "site" / "index.html").read_text()
    assert run_cli(["add", "--config", str(tmp_path / "paperbrief.yaml"), "--dry-run", "a1"]) == 0
    assert (st.data_dir / "out" / f"{day}.html").read_text() == daily
    assert "Added a1" in (st.data_dir / "out" / f"{day} added.html").read_text()
    assert (tmp_path / "site" / "index.html").read_text() == site


def test_quiet_day_says_why(tmp_path):
    st = load(tmp_path)
    assert runner.run(st, force=True) == 0
    assert runner.run(st, force=True) == 0
    log_text = (st.data_dir / "logs" / f"{date.today().isoformat()}.log").read_text()
    assert "every fetched paper was already seen" in log_text


def test_one_failed_scoring_batch_does_not_stop_the_run(tmp_path, monkeypatch):
    import pytest

    from paperbrief.llm.core import Ledger
    from paperbrief.models import Paper
    from paperbrief.pipeline import ai

    st = load(tmp_path)
    st.stages["rank"].batch_size = 2
    real_ask = ai.ask

    def flaky(stage, ledger, system, prompt, schema, label="call"):
        if label.startswith("rank papers 1-"):
            raise RuntimeError("bad answer")
        return real_ask(stage, ledger, system, prompt, schema, label)

    monkeypatch.setattr(ai, "ask", flaky)
    papers = [Paper(title=f"Paper {i}", url="u", source="s", venue="v") for i in range(4)]
    kept = ai.rank(papers, st, Ledger(), floor=0)
    assert {p.title for p in kept} == {"Paper 2", "Paper 3"}
    assert [p.score for p in papers[:2]] == [ai.UNSCORED, ai.UNSCORED]
    monkeypatch.setattr(ai, "ask", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(RuntimeError, match="every scoring batch failed"):
        ai.rank(papers, st, Ledger(), floor=0)


def test_stale_lock_is_replaced(tmp_path):
    import os
    import time

    from paperbrief.store import RunLock

    lock = tmp_path / "run.lock"
    lock.write_text("123")
    old = time.time() - 7 * 3600
    os.utime(lock, (old, old))
    with RunLock(lock):
        assert lock.read_text() == str(os.getpid())
    assert not lock.exists()


def test_every_feed_failing_is_a_failed_run(tmp_path):
    feeds = '  feeds:\n    - {name: Bad, type: rss, url: "https://broken.test/x"}'
    st = load(tmp_path, feeds=feeds)
    assert runner.run(st, force=True) == 1
    assert Store(st.data_dir / "state" / "seen.sqlite").get("last_success") is None


def test_overview_with_a_malformed_entry_keeps_the_digest(tmp_path, monkeypatch):
    from paperbrief.llm.core import Ledger
    from paperbrief.models import Paper
    from paperbrief.pipeline import ai

    st = load(tmp_path)
    p = Paper(title="A", url="u", source="s", venue="v", brief={"one_line": "x"})
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {"themes": ["t"], "start_with": [{"id": "p0"}, "junk"]})
    out = ai.overview([p], st, Ledger())
    assert out["start_with"] == [(p, "")]


def test_unscored_candidates_stay_unseen(tmp_path, monkeypatch):
    from paperbrief.pipeline import ai

    st = load(tmp_path)
    real_ask = ai.ask
    monkeypatch.setattr(ai, "ask", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert runner.run(st, force=True) == 1
    monkeypatch.setattr(ai, "ask", real_ask)
    assert runner.run(st, force=True) == 0
    assert any((tmp_path / "digests").glob("*.md"))


def test_rank_ignores_ids_from_other_batches(tmp_path, monkeypatch):
    from paperbrief.llm.core import Ledger
    from paperbrief.models import Paper
    from paperbrief.pipeline import ai

    st = load(tmp_path)
    st.stages["rank"].batch_size = 1
    monkeypatch.setattr(
        ai, "ask", lambda *a, **k: {"papers": [{"id": "p1", "score": 9, "group": "wildcard", "reason": "r"}]}
    )
    papers = [Paper(title=f"Paper number {i}", url="u", source="s", venue="v") for i in range(2)]
    kept = ai.rank(papers, st, Ledger(), floor=0)
    assert [p.title for p in kept] == ["Paper number 1"]


def test_preview_writes_no_markdown_or_site(tmp_path):
    st = load(tmp_path)
    assert runner.run(st, dry_run=True, force=True) == 0
    assert (st.data_dir / "out" / f"{date.today().isoformat()}.html").exists()
    assert not (tmp_path / "digests").exists() and not (tmp_path / "site").exists()


def test_litellm_uses_a_keyring_key(monkeypatch):
    import sys
    import types

    from paperbrief.config.schema import Stage
    from paperbrief.llm import engines

    sent = {}

    def completion(**kw):
        sent.update(kw)
        msg = types.SimpleNamespace(content='{"ok": "yes"}')
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=None)

    fake = types.SimpleNamespace(completion=completion, completion_cost=lambda **k: 0.0)
    monkeypatch.setitem(sys.modules, "litellm", fake)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(engines.secrets, "get", lambda name: "kr-key" if name == "ANTHROPIC_API_KEY" else "")
    engines.litellm_call(Stage(provider="litellm", model="anthropic/claude-x"), "s", "p", {"type": "object"})
    assert sent["api_key"] == "kr-key"


def test_trace_keep_days_zero_writes_no_traces(tmp_path):
    st = load(tmp_path)
    st.config.storage.trace_keep_days = 0
    assert runner.run(st, force=True) == 0
    assert not list((st.data_dir / "logs" / "trace").glob("*/*.json"))
