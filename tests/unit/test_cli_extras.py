"""demo, open, secret, init provider detection, doctor advice, per-config schedules, budget and CLI environment."""

import threading
import time

import pytest

from paperbrief import cli, schedule
from paperbrief.config import loader
from paperbrief.config.schema import Budget, Stage
from paperbrief.llm import core, engines
from tests.conftest import write_config


def run_cli(argv):
    try:
        cli.main(argv)
    except SystemExit as e:
        return e.code
    return 0


def test_demo_writes_a_sample_offline(tmp_path, capsys, monkeypatch):
    opened = []
    monkeypatch.setattr(cli, "_open", opened.append)
    assert run_cli(["demo", "--dir", str(tmp_path), "--open"]) == 0
    page = (tmp_path / "paperbrief-demo.html").read_text(encoding="utf-8")
    assert "Start with" in page and "full text" in page
    assert opened == [tmp_path / "paperbrief-demo.html"]
    assert "real arXiv papers" in capsys.readouterr().out


def test_open_shows_the_newest_page(tmp_path, capsys, monkeypatch):
    path = write_config(tmp_path)
    assert run_cli(["open", "--config", str(path), "--print"]) == 1
    out = tmp_path / "paperbrief-data" / "out"
    (out / "2026-12-01.html").write_text("a", encoding="utf-8")
    time.sleep(0.01)
    (out / "2026-12-02.html").write_text("b", encoding="utf-8")
    capsys.readouterr()
    assert run_cli(["open", "--config", str(path), "--print"]) == 0
    assert capsys.readouterr().out.strip().endswith("2026-12-02.html")


def test_secret_list_and_check_show_where_not_what(tmp_path, capsys, monkeypatch):
    path = write_config(tmp_path, extra="  slack: {enabled: true}")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example.test/very-secret-value")
    assert run_cli(["secret", "list", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "SLACK_WEBHOOK_URL" in out and "set (environment)" in out and "very-secret-value" not in out
    assert run_cli(["secret", "check", "TELEGRAM_BOT_TOKEN"]) == 0
    assert "not set" in capsys.readouterr().out
    assert run_cli(["secret", "delete", "X"]) == 1
    assert run_cli(["secret", "set"]) == 1


def test_init_picks_a_preset_that_works_here(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/codex" if name == "codex" else None)
    assert cli.ready_presets() == ["codex-cli"]
    assert "the `claude` command" in cli.missing_for("claude-cli")
    assert run_cli(["init", "--dir", str(tmp_path), "--non-interactive", "--packs", "ml"]) == 0
    assert "preset: codex-cli" in (tmp_path / "paperbrief.yaml").read_text(encoding="utf-8")


def test_init_model_override_reaches_every_stage(tmp_path):
    argv = ["init", "--dir", str(tmp_path), "--non-interactive", "--preset", "free-local", "--model", "qwen3:8b"]
    assert run_cli(argv) == 0
    st = loader.load(str(tmp_path / "paperbrief.yaml"))
    assert {s.model for s in st.stages.values() if s.enabled} == {"ollama/qwen3:8b"}


def test_init_ai_without_a_model_for_free_local_explains(tmp_path):
    argv = ["init", "--dir", str(tmp_path), "--non-interactive", "--preset", "gemini", "--ai", "I study X"]
    code = run_cli(argv)
    assert isinstance(code, str) and "--model" in code


def test_doctor_advice(tmp_path, monkeypatch):
    feeds = "  feeds:\n    - {name: arXiv test, type: arxiv, categories: [cs.CV]}"
    path = write_config(tmp_path, feeds=feeds)
    text = path.read_text(encoding="utf-8").replace(
        "    core: {weight: 3, terms: [histopathology, tumour, CRISPR, cells, foundation model]}",
        "    core: {terms: []}",
    )
    text = text.replace("I study tumour microenvironments with AI on tissue images.", "Describe your research here.")
    path.write_text(text.replace("models: {preset: mock}", "models: {preset: anthropic}"), encoding="utf-8")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    tips = cli.advice(loader.load(str(path)))
    assert any("example text" in t for t in tips)
    assert any("no keywords or authors" in t and "arXiv test" in t for t in tips)
    assert any("ANTHROPIC_API_KEY is not set" in t for t in tips)


def test_each_config_gets_its_own_schedule(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = loader.load(str(write_config(tmp_path / "a")))
    b = loader.load(str(write_config(tmp_path / "b")))
    assert schedule.label(a) != schedule.label(b) and schedule.unit(a) != schedule.unit(b)
    line = schedule.cron_lines(a)[0]
    assert schedule._ours(line, a) and not schedule._ours(line, b)
    legacy = f"0 7 * * 1 cd x && python -m paperbrief run --config {a.path}  # paperbrief"
    assert schedule._ours(legacy, a) and not schedule._ours(legacy, b)


def test_parallel_calls_cannot_pass_the_call_cap():
    ledger = core.Ledger(Budget(max_calls=3))
    started, gate = [], threading.Event()

    def slow(stage, system, prompt, schema):
        started.append(1)
        gate.wait(2)
        return {"ok": 1}, 10, 0.0

    core_engine = core._engine
    core._engine = lambda provider: slow
    try:
        errors = []

        def call():
            try:
                core.ask(Stage(), ledger, "s", "p", {}, "x")
            except core.BudgetExceeded as exc:
                errors.append(exc)

        threads = [threading.Thread(target=call) for _ in range(6)]
        for t in threads:
            t.start()
        time.sleep(0.2)
        gate.set()
        for t in threads:
            t.join()
    finally:
        core._engine = core_engine
    assert len(started) == 3 and len(errors) == 3


def test_cli_engines_get_a_minimal_environment(monkeypatch):
    env = {
        "PATH": "/bin",
        "HOME": "/h",
        "LC_ALL": "C",
        "ANTHROPIC_API_KEY": "a",
        "OPENAI_API_KEY": "o",
        "PAPERBRIEF_SMTP_PASSWORD": "smtp",
        "SLACK_WEBHOOK_URL": "hook",
        "MY_TOOL": "x",
        "PAPERBRIEF_PASS_ENV": "MY_TOOL",
    }
    claude = engines.child_env("claude", env)
    codex = engines.child_env("codex", env)
    assert {"PATH", "HOME", "LC_ALL", "ANTHROPIC_API_KEY", "MY_TOOL"} <= set(claude)
    assert "OPENAI_API_KEY" not in claude and "ANTHROPIC_API_KEY" not in codex and "OPENAI_API_KEY" in codex
    for leaked in ("PAPERBRIEF_SMTP_PASSWORD", "SLACK_WEBHOOK_URL"):
        assert leaked not in claude and leaked not in codex


def test_subscription_cost_is_labelled():
    ledger = core.Ledger()
    ledger.record("claude-cli", 100, 0.5)
    ledger.record("litellm", 100, 0.25)
    assert "~$0.50 API-equivalent" in ledger.line() and "litellm: 1 calls, 100 tokens, ~$0.25" in ledger.line()


def test_auth_error_stops_other_briefs(tmp_path, monkeypatch):
    from paperbrief.models import Paper
    from paperbrief.pipeline import ai

    st = loader.load(str(write_config(tmp_path)))
    st.stages["brief"].parallel = 1
    st.config.brief.full_text = False
    calls = []

    def ask(*a, **k):
        calls.append(1)
        raise core.AuthError("log in")

    monkeypatch.setattr(ai, "ask", ask)
    papers = [Paper(title=f"Paper {i} title", url="u", source="s", venue="v") for i in range(5)]
    with pytest.raises(core.AuthError):
        ai.brief_all(papers, st, core.Ledger())
    assert len(calls) == 1


def test_a_chat_channel_enabled_by_hand_keeps_its_secret_name(tmp_path):
    path = write_config(tmp_path, extra="  slack: {enabled: true}\n  discord: {enabled: true}")
    d = loader.load(str(path)).config.delivery
    assert (d.slack.url_env, d.discord.url_env) == ("SLACK_WEBHOOK_URL", "DISCORD_WEBHOOK_URL")
