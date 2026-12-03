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
    a = P("Same Title", doi="10.1/a")
    b = P("same title!", arxiv_id="2612.00001")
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
