"""The second review's state and delivery findings: upgrade, outbox audience, crash windows, refusals, weekly."""

import hashlib
import re
import smtplib
import sqlite3
from datetime import date, timedelta

import httpx
import pytest

from paperbrief import deliver
from paperbrief.config import loader
from paperbrief.config.schema import Feed
from paperbrief.models import Paper
from paperbrief.pipeline import run as runner
from paperbrief.sources import feeds
from tests.conftest import write_config

GOOD = '    - {name: Good, type: rss, url: "https://example.test/nature.rss", skip_url_contains: ["/articles/d4"]}'
BAD = '    - {name: Bad, type: rss, url: "https://broken.test/x"}'


def load(tmp_path, **kw):
    st = loader.load(str(write_config(tmp_path, **kw)))
    runner.setup_logging(st)
    return st


def old_db(path, last_success, titles=()):
    """A state file as 0.1.2 wrote it: only `seen` and `meta`, ASCII-only title keys."""
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE seen (key TEXT PRIMARY KEY, first_seen TEXT, title TEXT)")
    db.execute("CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT)")
    db.execute("INSERT INTO meta VALUES ('last_success', ?)", (last_success,))
    for t in titles:
        old = re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()
        db.execute(
            "INSERT INTO seen VALUES (?, '2026-11-01', ?)", ("title:" + hashlib.sha1(old.encode()).hexdigest(), t)
        )
    db.commit()
    db.close()


def test_upgrade_keeps_the_old_date_for_a_feed_that_fails_on_the_first_run(tmp_path):
    st = load(tmp_path, feeds="  feeds:\n" + BAD + "\n" + GOOD)
    old = (date.today() - timedelta(days=22)).isoformat()
    old_db(st.dir("state") / "seen.sqlite", old)
    assert runner.run(st, force=True) == 0
    store = runner.open_store(st)
    assert store.feed_since("Bad") == date.fromisoformat(old) and store.feed_since("Good") == date.today()
    assert runner.windows(st, store, date.today())["Bad"] == date.fromisoformat(old)


def test_titles_seen_by_0_1_2_are_still_seen(tmp_path):
    st = load(tmp_path)
    old_db(st.dir("state") / "seen.sqlite", "2026-11-30", ["Editorial", "Über die Quantenmechanik"])
    store = runner.open_store(st)
    assert store.is_seen(Paper(title="Editorial", url="https://j.test/e1", source="s", venue="v"))
    assert store.is_seen(Paper(title="Über die Quantenmechanik", url="u", source="s", venue="v"))


def test_a_feed_that_never_worked_keeps_its_window(tmp_path):
    st = load(tmp_path, feeds="  feeds:\n" + BAD + "\n" + GOOD)
    store = runner.open_store(st)
    store.record_feeds(["Good"], {"Bad": "HTTPStatusError"}, ["Good", "Bad"])
    first_fail = date.today() - timedelta(days=10)
    store.db.execute("UPDATE feed_state SET failing_since = ? WHERE name = 'Bad'", (first_fail.isoformat(),))
    store.db.commit()
    assert runner.windows(st, store, date.today())["Bad"] == first_fail - timedelta(days=runner.FIRST_RUN_DAYS)


def chat_on(st, monkeypatch, url="https://hooks.example.test/a"):
    st.config.delivery.slack.enabled = True
    monkeypatch.setenv("SLACK_WEBHOOK_URL", url)


def test_a_retry_never_goes_to_a_new_destination(tmp_path, monkeypatch):
    st = load(tmp_path)
    chat_on(st, monkeypatch)
    posts = []
    monkeypatch.setattr(deliver, "_post", lambda url, body: (_ for _ in ()).throw(deliver.DeliveryError("down")))
    assert runner.run(st, force=True) == 1
    store = runner.open_store(st)
    assert [q.todo for q in store.outbox()[0]] == [["slack"]]
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example.test/someone-else")
    monkeypatch.setattr(deliver, "_post", lambda url, body: posts.append(url))
    sent, errors = deliver.retry_outbox(st, store)
    assert sent == [] and posts == [] and store.outbox()[0] == []


def test_each_config_file_owns_its_state_folder(tmp_path):
    path = write_config(tmp_path)
    st = loader.load(str(path))
    runner.open_store(st).set("last_success", "2026-11-30")
    lab = tmp_path / "lab.yaml"
    lab.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    st2 = loader.load(str(lab))
    assert st2.data_dir == tmp_path / "paperbrief-data-lab.yaml"
    assert runner.open_store(st2).get("last_success") is None  # a new profile starts empty: nothing copied
    import shutil

    moved = tmp_path.parent / (tmp_path.name + "-moved")  # a copy: Windows cannot move a folder with an open database
    shutil.copytree(tmp_path, moved)
    assert loader.load(str(moved / "paperbrief.yaml")).data_dir == moved / "paperbrief-data"


def test_a_0_x_state_folder_is_claimed_by_the_first_config(tmp_path):
    path = write_config(tmp_path)
    lab = tmp_path / "lab.yaml"
    lab.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    path.unlink()
    shared = tmp_path / "paperbrief-data" / "state"
    shared.mkdir(parents=True)
    old_db(shared / "seen.sqlite", "2026-11-30")
    st = loader.load(str(lab))
    assert st.data_dir == tmp_path / "paperbrief-data"
    assert runner.open_store(st).get("owner") == "lab.yaml"


def test_an_outbox_from_a_development_build_is_set_aside(tmp_path):
    st = load(tmp_path)
    db = sqlite3.connect(st.dir("state") / "seen.sqlite")
    db.execute("CREATE TABLE outbox (id TEXT PRIMARY KEY, created TEXT, payload TEXT, todo TEXT, last_error TEXT)")
    db.execute("INSERT INTO outbox VALUES ('x', '2026-12-03', '{}', '[\"slack\"]', NULL)")
    db.commit()
    db.close()
    store = runner.open_store(st)
    assert store.outbox() == ([], [])
    assert store.db.execute("SELECT COUNT(*) FROM outbox_dev_old").fetchone()[0] == 1


def test_local_only_digest_is_not_queued(tmp_path):
    st = load(tmp_path)
    assert runner.run(st, force=True) == 0
    assert runner.open_store(st).outbox() == ([], [])


def test_split_chat_resumes_after_the_parts_sent(tmp_path, monkeypatch):
    st = load(tmp_path)
    st.config.delivery.discord.enabled = True
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example.test/d")
    store = runner.open_store(st)
    body = "\n".join(f"line {i} " + "x" * 90 for i in range(60))
    box = store.outbox_add({"chat": body}, {"discord": deliver.destination(st, "discord")}, [])
    calls = []

    def flaky(url, payload):
        calls.append(payload["content"][:8])
        if len(calls) == 2:
            raise deliver.DeliveryError("rate limited")

    monkeypatch.setattr(deliver, "_post", flaky)
    assert deliver.retry_outbox(st, store)[1]
    assert store.outbox()[0][0].parts == {"discord": 1}
    calls.clear()
    monkeypatch.setattr(deliver, "_post", lambda url, payload: calls.append(payload["content"][:8]))
    assert deliver.retry_outbox(st, store)[1] == []
    total = len(deliver._chunks(body, 1900))
    assert len(calls) == total - 1 and store.outbox() == ([], []) and box


def test_smtp_partial_refusal_retries_only_the_refused(tmp_path, monkeypatch):
    st = load(tmp_path)
    e = st.config.delivery.email
    e.enabled, e.sender, e.to = True, "me@example.com", ["a@example.com", "b@example.com"]
    monkeypatch.setenv("PAPERBRIEF_SMTP_PASSWORD", "pw")
    sent_to = []

    class Server:
        refuse = {"b@example.com": (550, b"no such user")}

        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, *a):
            pass

        def send_message(self, msg):
            if "papers" in msg["Subject"]:
                sent_to.append(msg["To"])
            return dict(Server.refuse)

    monkeypatch.setattr(smtplib, "SMTP_SSL", Server)
    assert runner.run(st, force=True) == 1
    store = runner.open_store(st)
    (q,) = store.outbox()[0]
    assert q.payload["email_to"] == ["b@example.com"]
    Server.refuse = {}
    deliver.retry_outbox(st, store)
    assert sent_to == ["a@example.com, b@example.com", "b@example.com"] and store.outbox() == ([], [])


def test_weekly_schedule_sends_waiting_digests_on_a_day_off(tmp_path, monkeypatch):
    st = load(tmp_path)
    chat_on(st, monkeypatch)
    store = runner.open_store(st)
    store.outbox_add({"chat": "hello"}, {"slack": deliver.destination(st, "slack")}, [])
    posts = []
    monkeypatch.setattr(deliver, "_post", lambda url, body: posts.append(body))
    st.config.schedule.days = []
    assert runner.run(st) == 0 and posts == [{"text": "hello"}]
    assert runner.run(st) == 0 and len(posts) == 1


def test_an_expired_digest_is_saved_and_its_papers_stay_seen(tmp_path, monkeypatch):
    st = load(tmp_path)
    chat_on(st, monkeypatch)
    store = runner.open_store(st)
    p = Paper(title="A paper that was never delivered", url="u", source="s", venue="v", doi="10.1/lost")
    store.outbox_add({"chat": "c", "html": "<p>the digest</p>"}, {"slack": "x"}, [p])
    store.db.execute("UPDATE outbox SET created = ?", ((date.today() - timedelta(days=11)).isoformat(),))
    store.db.commit()
    st.config.schedule.days = []
    assert runner.run(st) == 1  # a day off still reports the dropped digest
    saved = list((st.data_dir / "out").glob("* undelivered.html"))
    assert saved and saved[0].read_text(encoding="utf-8") == "<p>the digest</p>" and store.is_seen(p)


def test_a_missing_secret_keeps_the_digest_queued(tmp_path, monkeypatch):
    st = load(tmp_path)
    chat_on(st, monkeypatch)
    store = runner.open_store(st)
    store.outbox_add({"chat": "c"}, {"slack": deliver.destination(st, "slack")}, [])
    monkeypatch.delenv("SLACK_WEBHOOK_URL")
    sent, errors = deliver.retry_outbox(st, store)
    assert sent == [] and "missing secret SLACK_WEBHOOK_URL" in errors[0] and len(store.outbox()[0]) == 1
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example.test/a")
    posts = []
    monkeypatch.setattr(deliver, "_post", lambda url, body: posts.append(url))
    assert deliver.retry_outbox(st, store)[1] == []
    assert posts == ["https://hooks.example.test/a"] and store.outbox() == ([], [])


def test_a_digest_queued_without_a_secret_goes_to_the_one_set_later(tmp_path, monkeypatch):
    st = load(tmp_path)
    st.config.delivery.slack.enabled = True
    store = runner.open_store(st)
    store.outbox_add({"chat": "c"}, {"slack": ""}, [])
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example.test/new")
    posts = []
    monkeypatch.setattr(deliver, "_post", lambda url, body: posts.append(url))
    deliver.retry_outbox(st, store)
    assert posts == ["https://hooks.example.test/new"] and store.outbox() == ([], [])


def test_selected_papers_survive_a_crash_before_the_outbox(tmp_path, monkeypatch):
    st = load(tmp_path)
    real, crashes = deliver.write_local, []

    def crash_once(*a, **k):
        if not crashes:
            crashes.append(1)
            raise KeyboardInterrupt
        return real(*a, **k)

    monkeypatch.setattr(deliver, "write_local", crash_once)
    with pytest.raises(KeyboardInterrupt):
        runner.run(st, force=True)
    store = runner.open_store(st)
    held, _ = store.pending()
    assert store.feed_since("Example RSS") == date.today() and len(held) >= 6
    st.feeds = []
    assert runner.run(st, force=True) == 0
    assert store.pending() == ([], 0) and any((tmp_path / "digests").glob("*.md"))


def test_outage_still_sends_held_papers(tmp_path, monkeypatch):
    st = load(tmp_path, feeds="  feeds:\n" + BAD)
    store = runner.open_store(st)
    store.hold([Paper(title="A held paper about tumour cells", url="https://x.test/h", source="s", venue="v")])
    assert runner.run(st, force=True) == 1
    md = next((tmp_path / "digests").glob("*.md")).read_text(encoding="utf-8")
    assert "A held paper about tumour cells" in md and store.feed_streak("Bad")[0] == 1


def test_a_crash_while_sending_loses_no_held_paper(tmp_path, monkeypatch):
    st = load(tmp_path)
    st.config.interests.max_candidates = 2
    monkeypatch.setattr(deliver, "publish", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        runner.run(st, force=True)
    store = runner.open_store(st)
    held, _ = store.pending()
    assert held and store.feed_since("Example RSS") == date.today()


def test_total_outage_counts_toward_the_failure_streak(tmp_path):
    st = load(tmp_path, feeds="  feeds:\n" + BAD)
    for _ in range(3):
        assert runner.run(st, force=True) == 1
    assert runner.open_store(st).feed_streak("Bad")[0] == 3


def test_preview_sees_held_papers_without_using_them(tmp_path):
    st = load(tmp_path)
    store = runner.open_store(st)
    store.hold([Paper(title="A held paper about tumour cells", url="https://x.test/h", source="s", venue="v")])
    st.feeds = []
    assert runner.run(st, dry_run=True, force=True) == 0
    assert "A held paper" in runner.last_html.read_text(encoding="utf-8")
    assert len(store.pending()[0]) == 1 and store.db.execute("SELECT tries FROM pending").fetchone()[0] == 1


def test_a_web_page_is_not_a_feed():
    page = b"<html><body><h1>Checking your browser</h1></body></html>"
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=page)))
    with pytest.raises(ValueError, match="not an RSS"):
        feeds.rss(Feed(name="x", type="rss", url="https://j.test/rss"), http, date.today())


def test_two_feeds_with_one_name_get_distinct_names(tmp_path):
    two = '  feeds:\n    - {name: Same, type: rss, url: "https://a.test/rss"}\n    - {name: Same, type: rss, url: "https://b.test/rss"}'
    st = loader.load(str(write_config(tmp_path, feeds=two)))
    assert [f.name for f in st.feeds] == ["Same", "Same (2)"] and any("Same (2)" in w for w in st.warnings)


def test_a_selected_paper_is_not_used_up_by_holding(tmp_path):
    st = load(tmp_path)
    store = runner.open_store(st)
    p = Paper(title="A paper held four times already", url="https://x.test/4", source="s", venue="v")
    for _ in range(4):
        store.hold([p])
    store.hold([p], count=False)
    assert store.pending()[0] and store.db.execute("SELECT tries FROM pending").fetchone()[0] == 4


def test_old_explicit_data_dir_still_keeps_profiles_apart(tmp_path):
    path = write_config(tmp_path, extra="storage: {data_dir: paperbrief-data}")
    st = loader.load(str(path))
    runner.open_store(st)
    lab = tmp_path / "lab.yaml"
    lab.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    assert loader.load(str(lab)).data_dir == tmp_path / "paperbrief-data-lab.yaml"


def test_rows_of_another_config_in_a_shared_folder_are_left_alone(tmp_path, monkeypatch):
    path = write_config(tmp_path, extra="storage: {data_dir: shared}")
    st = loader.load(str(path))
    other = runner.open_store(st)
    other.config_id = "lab.yaml"
    other.outbox_add({"chat": "c"}, {"slack": "x"}, [])
    assert runner.open_store(st).outbox() == ([], [])
    assert deliver.retry_outbox(st, runner.open_store(st)) == ([], [])
    assert other.has_outbox()


def test_an_expired_digest_that_cannot_be_saved_stays_queued(tmp_path, monkeypatch):
    st = load(tmp_path)
    store = runner.open_store(st)
    store.outbox_add({"chat": "c", "html": "<p>d</p>"}, {"slack": "x"}, [])
    store.db.execute("UPDATE outbox SET created = ?", ((date.today() - timedelta(days=11)).isoformat(),))
    store.db.commit()
    monkeypatch.setattr(type(st.dir("out")), "write_text", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    sent, errors = deliver.retry_outbox(st, store)
    assert "could not be saved" in errors[0] and store.outbox()[1]


def test_a_destination_learned_late_is_bound_for_later_parts(tmp_path, monkeypatch):
    st = load(tmp_path)
    st.config.delivery.discord.enabled = True
    store = runner.open_store(st)
    body = "\n".join(f"line {i} " + "x" * 90 for i in range(60))
    store.outbox_add({"chat": body}, {"discord": ""}, [])
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example.test/A")
    posts = []

    def first_part_only(url, payload):
        posts.append(url)
        if len(posts) == 2:
            raise deliver.DeliveryError("rate limited")

    monkeypatch.setattr(deliver, "_post", first_part_only)
    deliver.retry_outbox(st, store)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example.test/B")
    monkeypatch.setattr(deliver, "_post", lambda url, payload: posts.append(url))
    deliver.retry_outbox(st, store)
    assert "https://discord.example.test/B" not in posts and store.outbox() == ([], [])


def test_add_with_no_usable_score_sends_nothing(tmp_path, monkeypatch):
    from paperbrief.cli import main
    from paperbrief.pipeline import ai

    monkeypatch.setattr(
        "paperbrief.sources.resolve.resolve",
        lambda i, http: Paper(
            title=f"Added paper {i}", url="https://x.test", source="added", venue="v", doi=f"10.9/{i}"
        ),
    )
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {"papers": [{"id": "p0", "score": "high"}]})
    write_config(tmp_path)
    try:
        main(["add", "--config", str(tmp_path / "paperbrief.yaml"), "a1"])
    except SystemExit as e:
        assert e.code == 1
