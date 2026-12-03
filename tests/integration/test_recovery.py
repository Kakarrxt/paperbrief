"""State across runs: per-feed checkpoints, held papers, the delivery outbox."""

import json
from datetime import date, timedelta

from paperbrief import deliver
from paperbrief.cli import main
from paperbrief.config import loader
from paperbrief.models import Paper
from paperbrief.pipeline import run as runner
from paperbrief.store import Store
from tests.conftest import write_config

GOOD = '    - {name: Good, type: rss, url: "https://example.test/nature.rss", skip_url_contains: ["/articles/d4"]}'
BAD = '    - {name: Bad, type: rss, url: "https://broken.test/x"}'


def load(tmp_path, **kw):
    st = loader.load(str(write_config(tmp_path, **kw)))
    runner.setup_logging(st)
    return st


def store_of(st):
    return Store(st.dir("state") / "seen.sqlite")


def with_email_and_slack(st, monkeypatch):
    st.config.delivery.email.enabled = True
    st.config.delivery.email.sender = "a@example.com"
    st.config.delivery.email.to = ["b@example.com"]
    st.config.delivery.slack.enabled = True
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example.test/x")
    posts, mails = [], []
    monkeypatch.setattr(deliver, "_post", lambda url, payload: posts.append(payload))
    return posts, mails


def test_failed_channel_is_retried_alone_and_papers_are_not_briefed_again(tmp_path, monkeypatch):
    st = load(tmp_path)
    posts, mails = with_email_and_slack(st, monkeypatch)

    def down(*a, **k):
        raise deliver.DeliveryError("smtp down")

    monkeypatch.setattr(deliver, "send_email", down)
    assert runner.run(st, force=True) == 1
    store = store_of(st)
    boxes, _ = store.outbox()
    assert len(posts) == 2  # the digest, then the failure notice
    assert [todo for _, _, todo in boxes] == [["email"]]
    assert store.count() > 0 and store.get("last_success") is None

    monkeypatch.setattr(deliver, "send_email", lambda cfg, subject, text, html=None: mails.append(subject))
    assert runner.run(st, force=True) == 0
    assert len(mails) == 1 and "papers" in mails[0]
    assert len(posts) == 2  # Slack already had it
    assert store.outbox()[0] == []
    assert store.get("last_success") == date.today().isoformat()


def test_outbox_drops_channels_turned_off_and_old_digests(tmp_path):
    st = load(tmp_path)
    store = store_of(st)
    box = store.outbox_add({"subject": "s", "text": "t", "html": "h", "chat": "c"}, ["email"], [])
    sent, errors = deliver.retry_outbox(st, store)
    assert (sent, errors) == ([], []) and store.outbox()[0] == []
    store.outbox_add({"chat": "c"}, ["slack"], [])
    old = (date.today() - timedelta(days=5)).isoformat()
    store.db.execute("UPDATE outbox SET created = ?", (old,))
    store.db.commit()
    pending, dropped = store.outbox()
    assert pending == [] and len(dropped) == 1 and box not in dropped


def test_a_failed_feed_keeps_its_checkpoint(tmp_path):
    st = load(tmp_path, feeds="  feeds:\n" + BAD + "\n" + GOOD)
    assert runner.run(st, force=True) == 0
    store = store_of(st)
    today = date.today()
    assert store.feed_since("Good") == today and store.feed_since("Bad") is None
    starts = runner.windows(st, store, today)
    assert starts["Good"] == today and starts["Bad"] == today - timedelta(days=runner.FIRST_RUN_DAYS)
    store.db.execute(
        "UPDATE feed_state SET last_ok = ? WHERE name = 'Good'", ((today - timedelta(days=90)).isoformat(),)
    )
    store.db.commit()
    assert runner.windows(st, store, today)["Good"] == today - timedelta(days=runner.MAX_CATCH_UP_DAYS)
    assert runner.windows(st, store, today, since=date(2026, 1, 1)) == {
        "Bad": date(2026, 1, 1),
        "Good": date(2026, 1, 1),
    }


def test_a_feed_failing_three_runs_is_named_in_the_digest(tmp_path):
    st = load(tmp_path, feeds="  feeds:\n" + BAD + "\n" + GOOD)
    store = store_of(st)
    store.record_feeds(["Good"], {"Bad": "HTTPStatusError"}, ["Good", "Bad"])
    store.record_feeds(["Good"], {"Bad": "HTTPStatusError"}, ["Good", "Bad"])
    notes = runner._feed_notes(store, {"Bad": "HTTPStatusError"})
    assert "failed 3 runs in a row" in notes[0] and "doctor --feeds" in notes[0]
    store.record_feeds(["Good"], {}, ["Good"])
    assert store.feed_streak("Bad") == (0, None)


def test_held_papers_come_back_when_the_feed_no_longer_lists_them(tmp_path):
    st = load(tmp_path)
    st.config.interests.max_candidates = 1
    assert runner.run(st, force=True) == 0
    store = store_of(st)
    held, expired = store.pending()
    assert held and expired == 0
    st.feeds = []
    st.config.interests.max_candidates = 300
    for md in (tmp_path / "digests").glob("*.md"):
        md.unlink()
    assert runner.run(st, force=True) == 0
    md = next((tmp_path / "digests").glob("*.md")).read_text(encoding="utf-8")
    assert all(p.title in md for p in held)
    assert store.pending() == ([], 0)


def test_held_papers_expire(tmp_path):
    st = load(tmp_path)
    store = store_of(st)
    store.hold([Paper(title="An old held paper", url="https://x.test/1", source="s", venue="v")])
    old = (date.today() - timedelta(days=20)).isoformat()
    store.db.execute("UPDATE pending SET first_held = ?", (old,))
    store.db.commit()
    assert store.pending() == ([], 1)
    p = Paper(title="A paper held five times", url="https://x.test/2", source="s", venue="v")
    for _ in range(5):
        store.hold([p])
    assert store.pending() == ([], 1)


def test_unscored_candidates_are_held_not_lost(tmp_path, monkeypatch):
    from paperbrief.pipeline import ai

    st = load(tmp_path)
    monkeypatch.setattr(ai, "ask", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert runner.run(st, force=True) == 1
    held, _ = store_of(st).pending()
    assert len(held) >= 6


def test_dry_run_touches_no_state(tmp_path):
    st = load(tmp_path)
    assert runner.run(st, dry_run=True, force=True) == 0
    store = store_of(st)
    assert store.count() == 0 and store.pending() == ([], 0) and store.outbox() == ([], [])
    assert store.feed_since("Example RSS") is None


def test_second_digest_of_the_day_gets_its_own_files(tmp_path):
    st = load(tmp_path)
    ctx = {
        "day": "2026-12-03",
        "title": "PaperBrief",
        "stamp": "1700",
        "count": 0,
        "glance": {},
        "sections": [],
        "notes": [],
        "stats": {},
        "fields": [],
        "save_boxes": False,
        "site": False,
        "day_long": "x",
    }
    first = deliver.write_local(st, dict(ctx))
    second = deliver.write_local(st, dict(ctx))
    assert first[0].endswith("2026-12-03.html") and second[0].endswith("2026-12-03 1700.html")
    pages = json.loads((tmp_path / "site" / "digests.json").read_text(encoding="utf-8"))
    assert [p["file"] for p in pages] == ["2026-12-03-1700.html", "2026-12-03.html"]
    third = deliver.write_local(st, dict(ctx))
    assert third[0].endswith("2026-12-03 1700 2.html") and third[-1].endswith("2026-12-03-1700-2.html")


def test_add_waits_for_a_running_job(tmp_path, monkeypatch):
    import subprocess
    import sys

    monkeypatch.setattr(
        "paperbrief.sources.resolve.resolve",
        lambda i, http: Paper(
            title=f"Added paper {i}", url="https://x.test", source="added", venue="v", doi=f"10.9/{i}"
        ),
    )
    st = load(tmp_path)
    owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "paperbrief", "run"])
    try:
        (st.dir("state") / "run.lock").write_text(str(owner.pid), encoding="utf-8")
        try:
            main(["add", "--config", str(tmp_path / "paperbrief.yaml"), "a1"])
        except SystemExit as e:
            assert e.code == 4
    finally:
        owner.kill()
        owner.wait()
    assert store_of(st).count() == 0


def test_add_marks_seen_through_the_outbox(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "paperbrief.sources.resolve.resolve",
        lambda i, http: Paper(
            title=f"Added paper {i}", url="https://x.test", source="added", venue="v", doi=f"10.9/{i}"
        ),
    )
    st = load(tmp_path)
    try:
        main(["add", "--config", str(tmp_path / "paperbrief.yaml"), "a1"])
    except SystemExit as e:
        assert e.code == 0
    store = store_of(st)
    assert store.is_seen(Paper(title="x", url="", source="", venue="", doi="10.9/a1"))
    assert any((tmp_path / "digests").glob("*added*.md"))


def test_old_state_file_uses_last_success_for_every_feed(tmp_path):
    st = load(tmp_path)
    store = store_of(st)
    store.set("last_success", "2026-11-30")
    assert store.feed_since("Example RSS") == date(2026, 11, 30)
    store.record_feeds(["Example RSS"], {}, ["Example RSS"])
    assert store.feed_since("A feed added later") is None
