import json
import subprocess

import pytest

from paperbrief.config.schema import Budget, Stage
from paperbrief.llm import engines
from paperbrief.llm.core import AuthError, BudgetExceeded, Ledger, ask, extract_json, strict_schema

SCHEMA = {"type": "object", "properties": {"ok": {"type": "string"}}, "required": ["ok"]}


def test_extract_json_from_fenced_text():
    assert extract_json('Here:\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('noise {"b": [1, 2]} trailing') == {"b": [1, 2]}


def test_strict_schema_closes_every_object():
    s = strict_schema(
        {"type": "object", "properties": {"x": {"type": "object", "properties": {"y": {"type": "string"}}}}}
    )
    assert s["additionalProperties"] is False and s["required"] == ["x"]
    assert s["properties"]["x"]["additionalProperties"] is False


def test_fallback_model_is_used(monkeypatch, tmp_path):
    monkeypatch.setenv("PAPERBRIEF_MOCK_FAIL", "bad-model")
    ledger = Ledger(trace_dir=tmp_path)
    stage = Stage(provider="mock", model="bad-model", fallback=["good-model"])
    out = ask(
        stage, ledger, "sys", "prompt\n\n{}", {"type": "object", "properties": {"one_line": {"type": "string"}}}, "t"
    )
    assert "one_line" in out
    traces = sorted(tmp_path.glob("*.json"))
    assert len(traces) == 2 and json.loads(traces[0].read_text(encoding="utf-8"))["error"]


def test_budget_stops_calls():
    ledger = Ledger(Budget(max_calls=1))
    stage = Stage(provider="mock", model="m")
    ask(stage, ledger, "s", "p\n\n{}", {"type": "object", "properties": {"x": {"type": "string"}}})
    with pytest.raises(BudgetExceeded):
        ask(stage, ledger, "s", "p\n\n{}", {"type": "object", "properties": {"x": {"type": "string"}}})
    assert "mock: 1 calls" in ledger.line()


class Done:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def test_claude_cli_command_and_parse(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return Done(
            json.dumps(
                {
                    "is_error": False,
                    "structured_output": {"ok": "yes"},
                    "usage": {"input_tokens": 3, "output_tokens": 2},
                    "total_cost_usd": 0.01,
                }
            )
        )

    monkeypatch.setattr(engines, "_bin", lambda n, e: n)
    monkeypatch.setattr(subprocess, "run", fake_run)
    out, tokens, cost = engines.claude_cli(
        Stage(provider="claude-cli", model="claude-x", effort="high"), "sys", "p", SCHEMA
    )
    assert out == {"ok": "yes"} and tokens == 5 and cost == 0.01
    assert seen["cmd"][seen["cmd"].index("--effort") + 1] == "high"
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == ""


def test_codex_cli_command_and_tokens(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        out = cmd[cmd.index("-o") + 1]
        with open(out, "w") as f:
            f.write('{"ok": "yes"}')
        return Done(stdout="\x1b[2mtokens used\x1b[0m\n12,345\n")

    monkeypatch.setattr(engines, "_bin", lambda n, e: n)
    monkeypatch.setattr(subprocess, "run", fake_run)
    out, tokens, _ = engines.codex_cli(Stage(provider="codex-cli", model="gpt-x", effort="low"), "sys", "p", SCHEMA)
    assert out == {"ok": "yes"} and tokens == 12345
    assert "model_reasoning_effort=low" in seen["cmd"]


def test_codex_prompt_echo_is_not_a_login_error(monkeypatch):
    prompt = '[{"id": "p1", "abstract": "We study 401 errors and OAuth login flows."}]'

    def fake_run(cmd, input, **kw):  # codex prints the prompt it got, then its own error
        return Done(stdout="user\n" + input + "\nERROR: stream disconnected before completion", returncode=1)

    monkeypatch.setattr(engines, "_bin", lambda n, e: n)
    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(RuntimeError) as err:
        engines.codex_cli(Stage(provider="codex-cli", model="gpt-x"), "sys", prompt, SCHEMA)
    assert not isinstance(err.value, AuthError)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: Done(stderr="ERROR: 401 Unauthorized", returncode=1))
    with pytest.raises(AuthError):
        engines.codex_cli(Stage(provider="codex-cli", model="gpt-x"), "sys", prompt, SCHEMA)


def test_cli_timeout_message_hides_the_prompt(monkeypatch):
    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(engines, "_bin", lambda n, e: n)
    monkeypatch.setattr(subprocess, "run", slow)
    for call, provider in ((engines.claude_cli, "claude-cli"), (engines.codex_cli, "codex-cli")):
        with pytest.raises(RuntimeError) as err:
            call(Stage(provider=provider, model="m", timeout=5), "PRIVATE PROFILE TEXT", "p", SCHEMA)
        assert "timed out after 5 s" in str(err.value) and "PRIVATE" not in str(err.value)
        assert err.value.__cause__ is None and err.value.__suppress_context__


def test_cli_login_error_is_auth(monkeypatch):
    monkeypatch.setattr(engines, "_bin", lambda n, e: n)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: Done(stderr="Please log in", returncode=1))
    with pytest.raises(AuthError):
        engines.claude_cli(Stage(provider="claude-cli", model="m"), "s", "p", SCHEMA)


def test_litellm_passes_effort(monkeypatch):
    import types

    captured = {}
    fake = types.SimpleNamespace(
        completion=lambda **kw: (
            captured.update(kw)
            or types.SimpleNamespace(
                choices=[types.SimpleNamespace(message=types.SimpleNamespace(content='{"ok": "yes"}'))],
                usage=types.SimpleNamespace(total_tokens=7),
            )
        ),
        completion_cost=lambda completion_response: 0.002,
    )
    monkeypatch.setitem(__import__("sys").modules, "litellm", fake)
    out, tokens, cost = engines.litellm_call(
        Stage(provider="litellm", model="openai/x", effort="high"), "s", "p", SCHEMA
    )
    assert out == {"ok": "yes"} and tokens == 7 and cost == 0.002
    assert captured["reasoning_effort"] == "high" and captured["drop_params"] is True
    captured.clear()
    engines.litellm_call(Stage(provider="litellm", model="ollama/y"), "s", "p", SCHEMA)
    assert captured["model"] == "ollama/y" and "reasoning_effort" not in captured
