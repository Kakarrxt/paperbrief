"""Second review: malformed AI output, Retry-After forms, PubMed cap, old schedules, privacy boundaries."""

import subprocess
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from paperbrief import net, schedule
from paperbrief.config import loader
from paperbrief.config.schema import Feed
from paperbrief.llm.core import Ledger
from paperbrief.models import Paper
from paperbrief.pipeline import ai
from paperbrief.sources import _fetch, apis
from tests.conftest import write_config


def test_malformed_editor_and_overview_answers_are_skipped(tmp_path, monkeypatch):
    st = loader.load(str(write_config(tmp_path)))
    p = Paper(title="A paper", url="u", source="s", venue="v", brief={"one_line": "x"})
    for bad in ({"papers": ["junk", 3, None]}, {"papers": "junk"}, {"papers": [{"id": "p0", "brief": "junk"}]}):
        monkeypatch.setattr(ai, "ask", lambda *a, bad=bad, **k: bad)
        assert ai.edit_all([p], st, Ledger()) == ["editor pass covered 0 of 1 briefs"]
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {"themes": "junk", "start_with": {"id": "p0"}})
    assert ai.overview([p], st, Ledger()) == {"themes": [], "start_with": []}
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {"papers": [None, {"id": "p0", "score": "high"}, {"id": ["p0"]}]})
    lone = Paper(title="Paper", url="u", source="s", venue="v")
    with pytest.raises(RuntimeError, match="usable score"):
        ai.rank([lone], st, Ledger(), floor=0)
    assert lone.score == ai.UNSCORED
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {"themes": ["t"], "start_with": [{"id": ["p0"], "why": "w"}]})
    assert ai.overview([p], st, Ledger()) == {"themes": ["t"], "start_with": []}
    p.brief = {"one_line": "x"}
    full = {k: "text" for k in ai.brief_schema(st)["required"]}
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {"papers": [{"id": "p0", "brief": {**full, "key_findings": 7}}]})
    ai.edit_all([p], st, Ledger())
    assert p.brief == {"one_line": "x"}


def response(value):
    return httpx.Response(429, headers={"retry-after": value})


def test_retry_after_numbers_dates_and_zero():
    assert net._retry_after(response("0")) == 0.0
    assert net._retry_after(response("12")) == 12.0
    soon = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
    assert 20 <= net._retry_after(response(soon)) <= 30
    assert net._retry_after(response("not a date")) is None and net._retry_after(None) is None
    assert net._retry_after(response("Sun Nov  6 08:49:37 1994")) == 0.0  # the old asctime form, long past
    assert net._retry_after(response("nan")) is None


def test_pubmed_cap_is_reported_at_the_search_limit(monkeypatch):
    feed = Feed(name="P", type="pubmed", query="q", max_items=15000)
    monkeypatch.setitem(
        __import__("paperbrief.sources", fromlist=["FETCHERS"]).FETCHERS,
        "pubmed",
        lambda f, http, since: [Paper(title=f"T{i}", url="u", source="s", venue="v") for i in range(apis.PUBMED_MAX)],
    )
    papers, capped = _fetch(feed, None, None)
    assert len(papers) == apis.PUBMED_MAX and capped


def test_old_systemd_unit_for_this_config_is_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule.Path, "home", lambda: tmp_path / "home")
    calls = []
    monkeypatch.setattr(
        schedule.subprocess, "run", lambda cmd, **k: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")
    )
    st = loader.load(str(write_config(tmp_path)))
    st.config.schedule.backend = "systemd"
    units = tmp_path / "home" / ".config/systemd/user"
    units.mkdir(parents=True)
    (units / "paperbrief.service").write_text(
        f"ExecStart=python -m paperbrief run --config {st.path}\n", encoding="utf-8"
    )
    (units / "paperbrief.timer").write_text("[Timer]\n", encoding="utf-8")
    schedule.install(st)
    assert not (units / "paperbrief.service").exists() and (units / f"{schedule.unit(st)}.timer").exists()
    assert ["systemctl", "--user", "disable", "--now", "paperbrief.timer"] in calls


def test_windows_tasks_for_old_times_are_removed(tmp_path, monkeypatch):
    st = loader.load(str(write_config(tmp_path)))
    st.config.schedule.backend = "windows"
    jid = schedule.job_id(st)
    listing = f'"\\\\PaperBrief {jid} 0600","N/A","Ready"\n"\\\\Other task","N/A","Ready"\n'
    calls = []

    def run(cmd, **k):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, listing if cmd[:2] == ["schtasks", "/Query"] else "", "")

    monkeypatch.setattr(schedule.subprocess, "run", run)
    schedule.install(st)
    assert ["schtasks", "/Delete", "/F", "/TN", f"PaperBrief {jid} 0600"] in calls
    assert not any("Other task" in " ".join(c) for c in calls if "/Delete" in c)


def test_urls_from_feed_text_cannot_reach_local_addresses():
    for url in (
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "file:///etc/passwd",
        "http://10.0.0.5/x",
    ):
        assert not net.is_public(url), url
    assert net.is_public("https://8.8.8.8/x") and net.is_public("https://journal.example.test/a")
    assert net.is_public("https://[2606:4700:4700::1111]/x")

    def handler(request):
        if request.url.host == "journal.example.test":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
        return httpx.Response(200, text="secret")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        try:
            net.get_public(http, "https://journal.example.test/paper")
        except net.NotPublic as exc:
            assert "169.254.169.254" in str(exc)
        else:
            raise AssertionError("a redirect to a metadata address was followed")


def test_keyring_values_are_scrubbed(monkeypatch):
    import sys
    import types

    from paperbrief import secrets

    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(get_password=lambda s, n: "kr-very-secret-value"))
    monkeypatch.delenv("PAPERBRIEF_NO_KEYRING")
    assert secrets.get("LAB_WEBHOOK_HOOK") == "kr-very-secret-value"
    assert secrets.scrub("POST https://x.test/kr-very-secret-value failed") == "POST https://x.test/*** failed"


def test_webhook_url_with_its_own_query_is_masked(monkeypatch):
    from paperbrief import secrets

    hook = "https://discord.com/api/webhooks/123/tok-very-secret?thread_id=9"
    monkeypatch.setenv("LAB_DISCORD_WEBHOOK", hook)
    out = secrets.scrub(f"POST {hook} failed: 404")
    assert "tok-very-secret" not in out and out == "POST *** failed: 404"


def test_markdown_escapes_feed_and_model_text():
    from paperbrief import render

    p = Paper(
        title="Evil ]](javascript:x) <img src=x>\n# heading",
        url="https://a.test/x_(1)",
        source="s",
        venue="v",
        brief={"one_line": "a <b>x</b>"},
    )
    md = render.markdown(render.context([p], "T", {"fetched": 1, "candidates": 1, "selected": 1}, [], 1, None))
    assert "<img" not in md and "\n# heading" not in md and r"Evil \]\]" in md
    assert "(https://a.test/x_%281%29)" in md and "- [ ] save" in md
    q = Paper(
        title="a *bold* _it_ `code` \\ end",
        url="https://[2001:db8::1]/p",
        source="s",
        venue="v",
        brief={"one_line": "x"},
    )
    md = render.markdown(render.context([q], "T", {"fetched": 1, "candidates": 1, "selected": 1}, [], 1, None))
    assert r"a \*bold\* \_it\_ \`code\` \\ end" in md and "(https://[2001:db8::1]/p)" in md


def test_init_protects_env_in_an_existing_repository(tmp_path):
    from paperbrief.cli import main

    (tmp_path / ".gitignore").write_text("node_modules/", encoding="utf-8")
    try:
        main(["init", "--dir", str(tmp_path), "--non-interactive", "--preset", "mock", "--packs", "ml"])
    except SystemExit as e:
        assert e.code == 0
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines() == [
        "node_modules/",
        ".env",
        "paperbrief-data*/",
    ]


def test_unresolvable_hosts_are_refused(monkeypatch):
    monkeypatch.setattr(net, "_ips", lambda host: [])
    assert not net.is_public("https://does-not-resolve.example.test/x")


def test_old_jobs_are_removed_only_when_they_run_exactly_this_config(tmp_path, monkeypatch):
    st = loader.load(str(write_config(tmp_path)))
    assert schedule._runs_config(f"ExecStart=/usr/bin/python -m paperbrief run --config {st.path}", st)
    assert not schedule._runs_config(f"ExecStart=/usr/bin/python -m paperbrief run --config {st.path}.old", st)
    st.config.schedule.backend = "windows"
    listing = '"\\\\PaperBrief 0700","N/A","Ready"\n"\\\\PaperBrief 0800","N/A","Ready"\n'
    runs = {
        "PaperBrief 0700": f'"python" "-m" "paperbrief" "run" "--config" "{st.path}"',
        "PaperBrief 0800": '"python" "-m" "paperbrief" "run" "--config" "/other/paperbrief.yaml"',
    }
    calls = []

    def run(cmd, **k):
        calls.append(cmd)
        if cmd[:3] == ["schtasks", "/Query", "/FO"]:
            return subprocess.CompletedProcess(cmd, 0, listing, "")
        if cmd[:3] == ["schtasks", "/Query", "/TN"]:
            command, _, args = runs[cmd[3]].partition(" ")
            xml = f"<Exec><Command>{command}</Command><Arguments>{args.replace(chr(34), '&quot;')}</Arguments></Exec>"
            return subprocess.CompletedProcess(cmd, 0, xml, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(schedule.subprocess, "run", run)
    schedule.remove(st)
    deleted = [c[-1] for c in calls if c[:2] == ["schtasks", "/Delete"]]
    assert deleted == ["PaperBrief 0700"]


def test_commented_systemd_lines_do_not_count(tmp_path):
    st = loader.load(str(write_config(tmp_path)))
    assert not schedule._runs_config(f"# ExecStart=python -m paperbrief run --config {st.path}", st)
    assert not schedule._runs_config(f"Description=run --config {st.path}", st)


def test_markdown_values_cannot_start_a_list_or_heading():
    from paperbrief.render import _md_text

    assert _md_text("- x") == r"\- x" and _md_text("12. z") == r"12\. z" and _md_text("# H") == r"\# H"
    assert _md_text("2026 results") == "2026 results" and _md_text(7) == "7"


def test_non_finite_scores_and_bad_first_briefs(tmp_path, monkeypatch):
    st = loader.load(str(write_config(tmp_path)))
    st.config.brief.full_text = False
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {"papers": [{"id": "p0", "score": float("nan")}]})
    paper = Paper(title="Paper", url="u", source="s", venue="v")
    with pytest.raises(RuntimeError, match="usable score"):
        ai.rank([paper], st, Ledger(), floor=0)
    assert paper.score == ai.UNSCORED
    full = {k: "text" for k in ai.brief_schema(st)["required"]}
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {**full, "key_findings": 7})
    ai.brief_all([paper], st, Ledger())
    assert paper.brief == {}
