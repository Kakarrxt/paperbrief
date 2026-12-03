import plistlib

from paperbrief import render, schedule
from paperbrief.config import loader
from paperbrief.config.schema import Interests, KeywordTopic
from paperbrief.models import Paper
from paperbrief.pipeline.select import dedupe, prefilter, split
from paperbrief.store import RunLock, Store
from tests.conftest import write_config


def P(title, **kw):
    return Paper(title=title, url="u", source="s", venue="v", **kw)


def test_dedupe_by_doi_arxiv_and_title():
    a = P("Same Title Here", doi="10.1/a")
    b = P("same title here!", arxiv_id="2612.00001")
    c = P("Other", doi="10.1/A")
    assert len(dedupe([a, b, c])) == 1


def test_prefilter_weights_and_acronyms():
    it = Interests(
        keywords={"t": KeywordTopic(weight=2, terms=["WSI", "tumour"])}, min_keyword_score=2, exclude=["robot"]
    )
    keep = prefilter(
        [
            P("WSI analysis"),
            P("wsi lowercase is not the acronym"),
            P("Robot tumour"),
            P("x", abstract="a tumour study"),
        ],
        it,
    )
    titles = [p.title for p in keep]
    assert "WSI analysis" in titles and "x" in titles
    assert "wsi lowercase is not the acronym" not in titles and "Robot tumour" not in titles


def test_prefilter_without_keywords_keeps_all():
    assert len(prefilter([P("a"), P("b")], Interests())) == 2


def test_store_and_lock(tmp_path):
    s = Store(tmp_path / "seen.sqlite")
    p = P("Paper", doi="10.1/x")
    assert not s.is_seen(p)
    s.mark_seen([p])
    assert s.is_seen(P("Paper", doi="10.1/X"))
    lock = tmp_path / "run.lock"
    with RunLock(lock):
        try:
            with RunLock(lock):
                raise AssertionError("second lock should fail")
        except RuntimeError:
            pass
    assert not lock.exists()


def test_schedule_files(tmp_path):
    st = loader.load(str(write_config(tmp_path, extra="")))
    st.config.schedule.days = ["mon", "fri"]
    st.config.schedule.times = ["06:30", "18:00"]
    plist = plistlib.loads(schedule.launchd_plist(st))
    assert len(plist["StartCalendarInterval"]) == 4
    assert {"Weekday": 1, "Hour": 6, "Minute": 30} in plist["StartCalendarInterval"]
    service, timer = schedule.systemd_units(st)
    assert "OnCalendar=Mon,Fri *-*-* 06:30:00" in timer and "Persistent=true" in timer
    assert schedule.cron_lines(st)[0].startswith("30 6 * * 1,5 ")
    cmd = schedule.windows_commands(st)[0]
    assert cmd[cmd.index("/D") + 1] == "MON,FRI" and cmd[cmd.index("/ST") + 1] == "06:30"
    st.config.schedule.frequency = "weekly"
    assert schedule.run_days(st) == ["fri"]


def test_render_escapes_and_sections():
    papers = [
        P(
            f"Paper <{i}> & co",
            doi=f"10.1/{i}",
            score=10 - i,
            group="your-field",
            brief={"one_line": "Line <b>", "key_findings": ["f1"], "why_for_you": "Because."},
        )
        for i in range(3)
    ]
    papers.append(P("Failed", doi="10.1/f", score=5, group="wildcard", abstract="Abs."))
    ctx = render.context(
        papers,
        "PaperBrief",
        {"fetched": 9, "candidates": 4, "selected": 4},
        ["note"],
        2,
        {"themes": ["T1"], "start_with": [(papers[0], "why")]},
    )
    html = render.email_html(ctx)
    assert "Paper &lt;0&gt; &amp; co" in html and "Line &lt;b&gt;" in html
    assert "Top picks" in html and "Wildcards" in html and "The AI brief failed" in html
    md = render.markdown(ctx)
    assert "- [ ] save" in md and "## Today at a glance" in md
    assert [p.num for p in papers] == [1, 2, 3, 4]
    assert "T1" in render.chat(ctx) and "Paper <0>" in render.text(ctx)


def test_secrets_env_first(monkeypatch):
    from paperbrief import secrets

    monkeypatch.setenv("MY_SECRET", "abc12345")
    assert secrets.get("MY_SECRET") == "abc12345"
    assert secrets.redact("token abc12345 here", ["MY_SECRET"]) == "token *** here"
    assert secrets.get("NOT_SET_ANYWHERE") == ""


def test_keyword_matches_rank_before_unfiltered_journal_items():
    it = Interests(
        keywords={"t": KeywordTopic(weight=2, terms=["quantization"])}, min_keyword_score=2, max_candidates=2
    )
    journal = [P(f"Old journal paper {i}", always_pass=True) for i in range(5)]
    matches = [P("KV cache quantization"), P("Quantization of LLMs")]
    candidates, overflow = split(journal + matches, it)
    assert [c.title for c in candidates] == ["KV cache quantization", "Quantization of LLMs"]
    assert len(overflow) == 5


def test_chat_chunks_fit_and_are_never_empty():
    from paperbrief.deliver import _chunks

    text = "Title\n" + "x" * 4500 + "\n\nshort line\n" + "y" * 10
    parts = _chunks(text, 1900)
    assert all(0 < len(p) <= 1900 and p.strip() for p in parts)
    assert "".join(parts).replace("\n", "") == text.replace("\n", "")
    assert _chunks("", 1900) == [] and _chunks("a\nb", 1900) == ["a\nb\n"]


def test_smtp_verifies_certificates(monkeypatch):
    import ssl

    from paperbrief import deliver
    from paperbrief.config.schema import Email

    seen = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=60, context=None):
            if port == 465:
                seen["ssl"] = context

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            seen["starttls"] = context

        def login(self, *a):
            pass

        def send_message(self, msg):
            pass

    monkeypatch.setenv("PAPERBRIEF_SMTP_PASSWORD", "x")
    monkeypatch.setattr(deliver.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(deliver.smtplib, "SMTP", FakeSMTP)
    deliver._smtp(Email(enabled=True, sender="a@example.com", to=["b@example.com"]), "s", "t", None)
    deliver._smtp(
        Email(enabled=True, smtp_preset="outlook", sender="a@example.com", to=["b@example.com"]), "s", "t", None
    )
    for ctx in (seen["ssl"], seen["starttls"]):
        assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


def test_named_config_never_falls_back(tmp_path, monkeypatch):
    import pytest

    from paperbrief.config.loader import ConfigError, find_config

    (tmp_path / "paperbrief.yaml").write_text("version: 1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError, match="Config not found"):
        find_config(str(tmp_path / "moved.yaml"))
    assert find_config(None) == (tmp_path / "paperbrief.yaml").resolve()


def test_unreadable_crontab_is_left_alone(monkeypatch):
    import subprocess

    import pytest

    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="crontab: permission denied")

    monkeypatch.setattr(schedule.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="not changed"):
        schedule._read_crontab()
    assert calls == [["crontab", "-l"]]
    monkeypatch.setattr(
        schedule.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no crontab for user"),
    )
    assert schedule._read_crontab() == ""


def test_title_keys_are_unicode_safe_and_skip_weak_titles():
    from paperbrief.models import norm_title

    assert norm_title("Deep Learning: A Survey") == "deep learning a survey"
    a = Paper(title="基于深度学习的肿瘤图像分析方法研究", url="https://a.example/1", source="s", venue="v")
    b = Paper(title="面向蛋白质结构预测的图神经网络方法", url="https://a.example/2", source="s", venue="v")
    assert set(a.keys).isdisjoint(b.keys)
    e1 = Paper(title="Editorial", url="https://j.example/e1", source="s", venue="v")
    e2 = Paper(title="Editorial", url="https://j.example/e2", source="s", venue="v")
    assert set(e1.keys).isdisjoint(e2.keys)
    assert P("Correction", doi="10.1/c").keys == ["doi:10.1/c"]


def test_scrub_removes_query_strings_and_secret_values(monkeypatch):
    from paperbrief.secrets import scrub

    monkeypatch.setenv("OPENALEX_API_KEY", "abcdef123456")
    msg = "403 for url 'https://api.openalex.org/works?api_key=abcdef123456&search=x' token abcdef123456"
    out = scrub(msg)
    assert "abcdef123456" not in out and "api.openalex.org/works?[query removed]" in out


def test_lock_owner_command_match():
    from paperbrief.store import PAPERBRIEF_CMD

    for cmd in ("paperbrief run", "/usr/local/bin/paperbrief run --config x", "python3 -m paperbrief run"):
        assert PAPERBRIEF_CMD.search(cmd), cmd
    for cmd in ("/opt/src/paperbrief/.venv/bin/python -c pass", "paperbrief-other", "vim notes"):
        assert not PAPERBRIEF_CMD.search(cmd), cmd
