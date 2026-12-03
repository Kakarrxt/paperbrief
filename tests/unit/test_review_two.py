"""Second review: malformed AI output, Retry-After forms, PubMed cap, old schedules, privacy boundaries."""

import subprocess
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx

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
    monkeypatch.setattr(ai, "ask", lambda *a, **k: {"papers": [None, {"id": "p0", "score": "high"}]})
    assert ai.rank([Paper(title="Paper", url="u", source="s", venue="v")], st, Ledger(), floor=0)[0].score == 0


def response(value):
    return httpx.Response(429, headers={"retry-after": value})


def test_retry_after_numbers_dates_and_zero():
    assert net._retry_after(response("0")) == 0.0
    assert net._retry_after(response("12")) == 12.0
    soon = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
    assert 20 <= net._retry_after(response(soon)) <= 30
    assert net._retry_after(response("not a date")) is None and net._retry_after(None) is None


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
