"""Paper lookup, full text, the CLI engines, scheduling backends, keyring secrets, network waits and CLI checks."""

import io
import json
import subprocess
import sys
import types
from pathlib import Path

import httpx
import pytest

from paperbrief import cli, net, schedule, secrets
from paperbrief.config import loader
from paperbrief.config.schema import Stage
from paperbrief.llm import core, engines
from paperbrief.models import Paper
from paperbrief.pipeline import fulltext
from paperbrief.sources.resolve import resolve
from tests.conftest import write_config

LONG = "<p>" + "A long paragraph of open full text that is clearly more than eighty characters. " * 3 + "</p>"
ARXIV_ABS = (
    '<meta name="citation_title" content="A Title"><meta name="citation_author" content="Ada Lovelace">'
    '<meta name="citation_abstract" content="An abstract."><meta name="citation_date" content="2026/12/01">'
)


def client(routes: dict):
    def handler(request):
        url = str(request.url)
        for needle, (code, body, ctype) in routes.items():
            if needle in url:
                content = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                return httpx.Response(code, content=content, headers={"content-type": ctype})
        return httpx.Response(404, text="none")

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_resolve_arxiv_doi_biorxiv_and_title():
    http = client(
        {
            "arxiv.org/abs/2401.01234": (200, ARXIV_ABS, "text/html"),
            "api.crossref.org/works?": (200, {"message": {"items": [{"DOI": "10.5555/x1"}]}}, "application/json"),
            "api.crossref.org/works/10.5555/x1": (
                200,
                {
                    "message": {
                        "title": ["Crossref Paper"],
                        "URL": "https://pub.test/x1",
                        "author": [{"given": "A", "family": "B"}],
                        "published": {"date-parts": [[2026, 11, 30]]},
                        "container-title": ["J"],
                    }
                },
                "application/json",
            ),
            "pub.test/x1": (
                200,
                '<meta name="citation_abstract" content="' + "Landing abstract. " * 20 + '">',
                "text/html",
            ),
            "api.biorxiv.org/details/biorxiv/10.1101/2026.01.01.1": (
                200,
                {
                    "collection": [
                        {
                            "title": "Preprint",
                            "server": "biorxiv",
                            "authors": "A; B",
                            "date": "2026-01-01",
                            "jatsxml": "https://x.test/j.xml",
                        }
                    ]
                },
                "application/json",
            ),
        }
    )
    a = resolve("arXiv:2401.01234", http)
    assert (a.title, a.authors, a.date, a.arxiv_id) == ("A Title", ["Ada Lovelace"], "2026-12-01", "2401.01234")
    d = resolve("title:some words", http)
    assert (
        d.title == "Crossref Paper"
        and d.authors == ["A B"]
        and d.date == "2026-11-30"
        and "Landing abstract" in d.abstract
    )
    b = resolve("https://doi.org/10.1101/2026.01.01.1", http)
    assert b.venue == "biorxiv" and b.fulltext_xml_url == "https://x.test/j.xml"
    with pytest.raises(httpx.HTTPStatusError):
        resolve("10.9999/missing", http)


def test_full_text_sources_in_order():
    body = LONG * 60
    http = client(
        {
            "arxiv.org/html/2401.00001": (200, f"<article>{body}</article>", "text/html"),
            "x.test/j.xml": (200, f"<article><body>{body}</body></article>", "application/xml"),
            "pub.test/open": (200, f'<div class="c-article-body">{body}</div>', "text/html"),
        }
    )
    a = Paper(title="t", url="u", source="s", venue="v", arxiv_id="2401.00001")
    assert len(fulltext.get_text(a, http, 5000)) == 5000 and a.read_level == "full text"
    j = Paper(title="t", url="u", source="s", venue="v", fulltext_xml_url="https://x.test/j.xml")
    assert fulltext.get_text(j, http, 10**6) and j.read_level == "full text"
    o = Paper(title="t", url="https://pub.test/open", source="s", venue="v", doi="10.1/o")
    assert fulltext.get_text(o, http, 10**6) and o.read_level == "full text"
    closed = Paper(title="t", url="https://pub.test/closed", source="s", venue="v", doi="10.1/c", abstract="abs")
    assert fulltext.get_text(closed, http, 10**6) == "abs" and closed.read_level == "abstract only"


def test_unpaywall_needs_a_contact(monkeypatch):
    http = client(
        {"api.unpaywall.org": (200, {"best_oa_location": {"url_for_pdf": "https://oa.test/p.pdf"}}, "application/json")}
    )
    assert fulltext._unpaywall_pdf("10.1/x", http) == ""
    monkeypatch.setenv("PAPERBRIEF_CONTACT_EMAIL", "me@example.org")
    assert fulltext._unpaywall_pdf("10.1/x", http) == "https://oa.test/p.pdf"


def fake_run(stdout="", stderr="", code=0, write=None):
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        if write:
            out = Path(cmd[cmd.index("-o") + 1])
            out.write_text(write, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, code, stdout, stderr)

    return run, calls


def test_claude_cli_engine(monkeypatch):
    monkeypatch.setenv("PAPERBRIEF_CLAUDE_BIN", "/bin/claude")
    env = {"structured_output": {"ok": "yes"}, "usage": {"input_tokens": 3, "output_tokens": 4}, "total_cost_usd": 0.01}
    run, calls = fake_run(json.dumps(env))
    monkeypatch.setattr(engines.subprocess, "run", run)
    answer, tokens, cost = engines.claude_cli(Stage(model="m"), "sys", "prompt", {"type": "object"})
    assert answer == {"ok": "yes"} and tokens == 7 and cost == 0.01
    cmd, kw = calls[0]
    assert "--tools" in cmd and kw["input"] == "prompt" and "PAPERBRIEF_SMTP_PASSWORD" not in kw["env"]
    run, _ = fake_run("", "Please run /login: not logged in", 1)
    monkeypatch.setattr(engines.subprocess, "run", run)
    with pytest.raises(core.AuthError):
        engines.claude_cli(Stage(model="m"), "s", "p", {})
    run, _ = fake_run(json.dumps({"is_error": True, "result": "overloaded"}))
    monkeypatch.setattr(engines.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="overloaded"):
        engines.claude_cli(Stage(model="m"), "s", "p", {})


def test_codex_cli_engine(monkeypatch):
    monkeypatch.setenv("PAPERBRIEF_CODEX_BIN", "/bin/codex")
    run, calls = fake_run("tokens used: 1,234", write='{"ok": "yes"}')
    monkeypatch.setattr(engines.subprocess, "run", run)
    answer, tokens, _ = engines.codex_cli(
        Stage(model="m", effort="high"), "sys", "prompt", {"type": "object", "properties": {}}
    )
    assert answer == {"ok": "yes"} and tokens == 1234
    assert "model_reasoning_effort=high" in calls[0][0]
    run, _ = fake_run("", "error: model gpt-x does not exist", 1)
    monkeypatch.setattr(engines.subprocess, "run", run)
    with pytest.raises(core.ModelNotFound):
        engines.codex_cli(Stage(model="gpt-x"), "s", "p", {})
    run, _ = fake_run("", "please run codex login", 1)
    monkeypatch.setattr(engines.subprocess, "run", run)
    with pytest.raises(core.AuthError):
        engines.codex_cli(Stage(model="m"), "s", "p", {})
    monkeypatch.delenv("PAPERBRIEF_CODEX_BIN")
    monkeypatch.setattr(engines.shutil, "which", lambda n: None)
    with pytest.raises(core.AuthError, match="not installed"):
        engines.codex_cli(Stage(model="m"), "s", "p", {})


def test_fallback_model_is_tried(monkeypatch):
    tried = []

    def engine(stage, *a):
        tried.append(stage.model)
        if stage.model == "first":
            raise RuntimeError("bad")
        return {"ok": 1}, 1, 0.0

    monkeypatch.setattr(core, "_engine", lambda provider: engine)
    assert core.ask(Stage(model="first", fallback=["second"]), core.Ledger(), "s", "p", {}) == {"ok": 1}
    assert tried == ["first", "second"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule.Path, "home", lambda: tmp_path / "home")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ["crontab", "-l"]:
            return subprocess.CompletedProcess(cmd, 0, "0 1 * * * other-job\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(schedule.subprocess, "run", run)
    monkeypatch.setattr(schedule.os, "getuid", lambda: 501, raising=False)
    return tmp_path, calls


def test_schedule_backends(home):
    tmp_path, calls = home
    st = loader.load(str(write_config(tmp_path)))
    for b in ("launchd", "systemd", "cron", "windows", "github-actions"):
        st.config.schedule.backend = b
        assert schedule.install(st)
        assert schedule.status(st)
        assert schedule.remove(st)
    assert (tmp_path / "home" / ".config/systemd/user").is_dir()
    crontab_writes = [c for c in calls if c == ["crontab", "-"]]
    assert len(crontab_writes) == 2
    assert any(c[:2] == ["schtasks", "/Create"] for c in calls)
    assert not list((tmp_path / "home" / "Library/LaunchAgents").glob("*.plist"))


def test_keyring_secrets(monkeypatch):
    store = {}
    fake = types.SimpleNamespace(
        get_password=lambda svc, n: store.get(n),
        set_password=lambda svc, n, v: store.__setitem__(n, v),
        delete_password=lambda svc, n: store.pop(n),
    )
    monkeypatch.setitem(sys.modules, "keyring", fake)
    monkeypatch.delenv("PAPERBRIEF_NO_KEYRING")
    assert secrets.put("MY_TOKEN", "v") and secrets.get("MY_TOKEN") == "v" and secrets.where("MY_TOKEN") == "keyring"
    monkeypatch.setenv("MY_TOKEN", "from-env")
    assert secrets.where("MY_TOKEN") == "environment"
    monkeypatch.delenv("MY_TOKEN")
    assert secrets.delete("MY_TOKEN") and secrets.where("MY_TOKEN") == ""
    assert not secrets.delete("MY_TOKEN")
    assert secrets.redact("x v y", []) == "x v y"


def test_wait_for_network(monkeypatch):
    import importlib
    import socket

    real = importlib.reload(net)
    tries = []

    def getaddrinfo(host, port):
        tries.append(host)
        if len(tries) < 3:
            raise OSError("down")
        return []

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(real.time, "sleep", lambda s: None)
    assert real.wait_for_network(5) and len(tries) == 3
    tries.clear()
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: (_ for _ in ()).throw(OSError("down")))
    assert not real.wait_for_network(1)


def test_polite_hosts_space_requests(monkeypatch):
    clock = [100.0]
    waits = []
    monkeypatch.setattr(net, "POLITE_HOSTS", {"slow.test": 3.0})
    monkeypatch.setattr(net.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(net.time, "sleep", lambda s: waits.append(s) or clock.__setitem__(0, clock[0] + s))
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as http:
        net.get(http, "https://slow.test/a")
        net.get(http, "https://slow.test/b")
    assert waits == [3.0]


def run_cli(argv):
    try:
        cli.main(argv)
    except SystemExit as e:
        return e.code
    return 0


def test_doctor_with_mock_ai_and_feeds(tmp_path, capsys):
    path = write_config(tmp_path)
    assert run_cli(["doctor", "--config", str(path), "--feeds"]) == 0
    out = capsys.readouterr().out
    assert "ai mock/mock: ok" in out and "feed Example RSS: ok" in out and "All checks passed" in out


def test_doctor_reports_missing_secrets_and_bad_config(tmp_path, capsys):
    path = write_config(tmp_path, extra="  telegram: {enabled: true}")
    assert run_cli(["doctor", "--config", str(path), "--no-ai"]) == 1
    assert "TELEGRAM_BOT_TOKEN: MISSING" in capsys.readouterr().out
    path.write_text("version: 1\nnope: 1\n", encoding="utf-8")
    assert run_cli(["doctor", "--config", str(path)]) == 1
    assert "config: FAIL" in capsys.readouterr().out


def test_sources_and_models_listing(capsys, monkeypatch):
    assert run_cli(["sources", "list", "--pack", "ml"]) == 0
    assert "arXiv ML and vision" in capsys.readouterr().out
    assert run_cli(["models"]) == 0
    assert "subscription-cli" in capsys.readouterr().out
    monkeypatch.setattr(cli.shutil, "which", lambda n: None)
    assert run_cli(["models", "ollama"]) == 1


def test_guided_init(tmp_path, monkeypatch):
    answers = "ml,nope\n2\n\nFrench\nI study graphs.\nmon,wed\n06:30\nn\n"
    monkeypatch.setattr("sys.stdin", io.StringIO(answers))
    assert run_cli(["init", "--dir", str(tmp_path)]) == 0
    st = loader.load(str(tmp_path / "paperbrief.yaml"))
    assert st.config.sources.packs == ["ml"] and st.config.profile.language == "French"
    assert st.config.schedule.days == ["mon", "wed"] and st.config.schedule.times == ["06:30"]
    assert "I study graphs." in st.profile_text
    assert run_cli(["init", "--dir", str(tmp_path), "--non-interactive"]) != 0


def test_init_ai_drafts_a_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "paperbrief.sources.resolve.resolve",
        lambda i, http: Paper(title="Seed paper title", url="u", source="s", venue="v", abstract="a"),
    )
    argv = [
        "init",
        "--dir",
        str(tmp_path),
        "--non-interactive",
        "--preset",
        "mock",
        "--ai",
        "I study X",
        "--seeds",
        "2401.1",
    ]
    assert run_cli(argv) == 0
    text = (tmp_path / "paperbrief.yaml").read_text(encoding="utf-8")
    assert '["mock", "test"]' in text and (tmp_path / "profile.md").read_text(encoding="utf-8").startswith(
        "Mock profile"
    )
