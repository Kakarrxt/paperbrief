"""Engines. Each takes (stage, system, prompt, schema) and returns (answer dict, tokens, cost in USD)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from paperbrief import secrets
from paperbrief.config.schema import Stage
from paperbrief.llm.core import AUTH_WORDS, AuthError, ModelNotFound, extract_json, strict_schema

ANSI = re.compile(r"\x1b\[[0-9;]*m")


# What the CLI engines get from our environment. Everything else (mail passwords, webhook URLs, other
# providers' keys) stays out of the child process. PAPERBRIEF_PASS_ENV adds names, comma-separated.
BASE_ENV = {
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TZ", "TMPDIR", "TMP", "TEMP",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "NODE_OPTIONS",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "WINDIR", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "PROGRAMFILES", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "USERNAME",
}  # fmt: skip
BASE_PREFIXES = ("LC_", "XDG_")
ENGINE_PREFIXES = {
    "claude": ("ANTHROPIC_", "CLAUDE_", "AWS_", "GOOGLE_", "CLOUD_ML_", "VERTEX_"),
    "codex": ("OPENAI_", "CODEX_", "AZURE_OPENAI_"),
}


def child_env(engine: str, environ: dict[str, str] | None = None) -> dict[str, str]:
    src = dict(os.environ if environ is None else environ)
    extra = {n.strip() for n in src.get("PAPERBRIEF_PASS_ENV", "").split(",") if n.strip()}
    keep = BASE_PREFIXES + ENGINE_PREFIXES.get(engine, ())
    return {k: v for k, v in src.items() if k in BASE_ENV or k in extra or k.startswith(keep)}


def _bin(name: str, env: str) -> str:
    path = os.environ.get(env) or shutil.which(name)
    if not path:
        raise AuthError(f"`{name}` is not installed or not on PATH (set {env} to its full path).")
    return path


def _run_cli(engine: str, cmd: list[str], prompt: str, timeout: int) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, env=child_env(engine))
    except subprocess.TimeoutExpired:
        # The default message holds the whole command line, which carries the system prompt with the reader profile.
        raise RuntimeError(f"{engine} timed out after {timeout} s") from None


def claude_cli(stage: Stage, system: str, prompt: str, schema: dict) -> tuple[dict, int, float]:
    cmd = [
        _bin("claude", "PAPERBRIEF_CLAUDE_BIN"),
        "-p",
        "--model",
        stage.model,
        "--effort",
        stage.effort,
        "--output-format",
        "json",
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--system-prompt",
        system,
        "--json-schema",
        json.dumps(schema),
    ]
    proc = _run_cli("claude", cmd, prompt, stage.timeout)
    raw = proc.stdout.strip()
    if proc.returncode != 0 or not raw:
        if any(w in (raw + proc.stderr).lower() for w in AUTH_WORDS):
            raise AuthError("Claude Code is not logged in. Run `claude` once and log in.")
        raise RuntimeError(f"claude exited {proc.returncode}: {(proc.stderr or raw).strip()[:400]}")
    env = json.loads(raw)
    u = env.get("usage") or {}
    tokens = sum(
        int(u.get(k) or 0)
        for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    if env.get("is_error"):
        msg = str(env.get("result", ""))
        if any(w in msg.lower() for w in AUTH_WORDS):
            raise AuthError("Claude Code is not logged in. Run `claude` once and log in.")
        raise RuntimeError(f"claude error: {msg[:400]}")
    data = env.get("structured_output")
    return (
        (data if isinstance(data, dict) else extract_json(str(env.get("result", "")))),
        tokens,
        float(env.get("total_cost_usd") or 0),
    )


def codex_cli(stage: Stage, system: str, prompt: str, schema: dict) -> tuple[dict, int, float]:
    with tempfile.TemporaryDirectory(prefix="paperbrief-codex-") as tmp:
        schema_path, out_path = Path(tmp) / "schema.json", Path(tmp) / "out.json"
        schema_path.write_text(json.dumps(strict_schema(schema)), encoding="utf-8")
        cmd = [
            _bin("codex", "PAPERBRIEF_CODEX_BIN"),
            "exec",
            "-m",
            stage.model,
            "-c",
            f"model_reasoning_effort={stage.effort}",
            "-c",
            "notify=[]",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-C",
            tmp,
            "--output-schema",
            str(schema_path),
            "-o",
            str(out_path),
            "-",
        ]
        full = f"{system}\n\nDo not run commands or read files. Everything you need is below. Answer only with the JSON object.\n\n{prompt}"
        proc = _run_cli("codex", cmd, full, stage.timeout)
        logs = ANSI.sub("", proc.stdout + proc.stderr).lower()
        used = re.search(r"tokens used\s*:?\s*([\d,]+)", logs)
        tokens = int(used.group(1).replace(",", "")) if used else 0
        if proc.returncode != 0 or not out_path.exists() or not out_path.read_text(encoding="utf-8").strip():
            # codex echoes the prompt into its output; an abstract that mentions "401" or "login" must not read as
            # a login error, so only the lines codex wrote itself are checked.
            sent = {line.strip() for line in full.lower().splitlines() if line.strip()}
            own = "\n".join(line for line in logs.splitlines() if line.strip() not in sent)
            if any(w in own for w in AUTH_WORDS):
                raise AuthError("Codex is not logged in. Run `codex login`.")
            if "model" in own and any(
                w in own for w in ("not found", "does not exist", "not supported", "unknown model")
            ):
                raise ModelNotFound(f"Codex model {stage.model} is not available")
            raise RuntimeError(f"codex exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[-400:]}")
        return extract_json(out_path.read_text(encoding="utf-8")), tokens, 0.0


# LiteLLM reads these from the environment; a key stored with `paperbrief secret set` is passed explicitly.
API_KEY_ENV = {
    "anthropic/": "ANTHROPIC_API_KEY",
    "openai/": "OPENAI_API_KEY",
    "gemini/": "GEMINI_API_KEY",
    "openrouter/": "OPENROUTER_API_KEY",
}


def litellm_call(stage: Stage, system: str, prompt: str, schema: dict) -> tuple[dict, int, float]:
    try:
        import litellm
    except ImportError:
        raise AuthError("LiteLLM is not installed. Run: pip install 'paperbrief[api]'") from None
    kwargs: dict = {
        "model": stage.model,
        "messages": [
            {
                "role": "system",
                "content": system
                + "\n\nAnswer only with a JSON object that matches this schema:\n"
                + json.dumps(schema),
            },
            {"role": "user", "content": prompt},
        ],
        "timeout": stage.timeout,
        "drop_params": True,
        "response_format": {"type": "json_object"},
    }
    if stage.max_tokens:
        kwargs["max_tokens"] = stage.max_tokens
    key_env = next((env for prefix, env in API_KEY_ENV.items() if stage.model.startswith(prefix)), "")
    if key_env and not os.environ.get(key_env):
        key = secrets.get(key_env)
        if key:
            kwargs["api_key"] = key
    if not stage.model.startswith("ollama/"):
        kwargs["reasoning_effort"] = stage.effort
    try:
        resp = litellm.completion(**kwargs)
    except Exception as exc:
        name = type(exc).__name__
        if "Authentication" in name or "PermissionDenied" in name:
            raise AuthError(f"{stage.model}: {exc}") from None
        if "NotFound" in name:
            raise ModelNotFound(f"{stage.model}: {exc}") from None
        raise
    content = resp.choices[0].message.content or ""
    usage = getattr(resp, "usage", None)
    tokens = int(getattr(usage, "total_tokens", 0) or 0) if usage else 0
    try:
        cost = float(litellm.completion_cost(completion_response=resp) or 0)
    except Exception:
        cost = 0.0
    return extract_json(content), tokens, cost


def _seed(s: str) -> int:
    return int(hashlib.sha1(s.encode()).hexdigest()[:8], 16)


def mock(stage: Stage, system: str, prompt: str, schema: dict) -> tuple[dict, int, float]:
    """Deterministic fake answers shaped like the real ones; used for tests and `--preset mock` demos."""
    if os.environ.get("PAPERBRIEF_MOCK_FAIL") and stage.model in os.environ["PAPERBRIEF_MOCK_FAIL"].split(","):
        raise RuntimeError(f"mock failure for {stage.model}")
    props = schema.get("properties", {})
    payload = prompt.split("\n\n", 1)[1] if "\n\n" in prompt else "{}"
    if "papers" in props and "score" in props["papers"]["items"]["properties"]:
        items = json.loads(payload)
        groups = props["papers"]["items"]["properties"]["group"]["enum"]
        return (
            {
                "papers": [
                    {
                        "id": it["id"],
                        "score": 5 + _seed(it["title"]) % 6,
                        "group": groups[_seed(it["title"]) % len(groups)],
                        "reason": "Mock reason.",
                    }
                    for it in items
                ]
            },
            10 * len(items),
            0.0,
        )
    if "papers" in props:
        items = json.loads(payload)
        return {"papers": [{"id": it["id"], "group": it["group"], "brief": it["brief"]} for it in items]}, 5, 0.0
    if "themes" in props:
        items = json.loads(payload)
        return (
            {
                "themes": ["Mock theme one.", "Mock theme two."],
                "start_with": [{"id": it["id"], "why": "Mock pick."} for it in items[:2]],
            },
            5,
            0.0,
        )
    if "keywords" in props:
        packs = props["packs"]["items"].get("enum", ["ml"])
        return (
            {
                "description": "Mock profile.",
                "keywords": [{"name": "core", "terms": ["mock", "test"]}],
                "authors": [],
                "packs": packs[:1],
            },
            5,
            0.0,
        )
    title = re.search(r'"title": "([^"]+)"', prompt)
    t = title.group(1) if title else "this paper"
    brief: dict[str, Any] = {k: f"Mock {k.replace('_', ' ')} for {t}." for k in props}
    if "key_findings" in props:
        brief["key_findings"] = ["Mock finding one.", "Mock finding two."]
    if "read_advice" in props:
        brief["read_advice"] = "read"
    return brief, 20, 0.0
