"""Named model presets. A preset fills every stage; any stage in the config overrides it."""

from __future__ import annotations

SET_ME = "<set-me>"

PRESETS: dict[str, dict[str, dict]] = {
    "subscription-cli": {
        "rank": {"provider": "codex-cli", "model": "gpt-6.2-sol", "effort": "medium", "parallel": 1, "batch_size": 60},
        "brief": {"provider": "codex-cli", "model": "gpt-6.2-sol", "effort": "high", "parallel": 8},
        "edit": {
            "provider": "claude-cli",
            "model": "claude-opus-5-5",
            "effort": "medium",
            "parallel": 1,
            "batch_size": 10,
        },
        "overview": {"provider": "claude-cli", "model": "claude-opus-5-5", "effort": "medium"},
    },
    "claude-cli": {
        "rank": {
            "provider": "claude-cli",
            "model": "claude-haiku-5-5",
            "effort": "low",
            "parallel": 1,
            "batch_size": 60,
        },
        "brief": {"provider": "claude-cli", "model": "claude-sonnet-5-5", "effort": "medium", "parallel": 4},
        "edit": {
            "provider": "claude-cli",
            "model": "claude-opus-5-5",
            "effort": "medium",
            "parallel": 1,
            "batch_size": 10,
        },
        "overview": {"provider": "claude-cli", "model": "claude-opus-5-5", "effort": "low"},
    },
    "codex-cli": {
        "rank": {"provider": "codex-cli", "model": "gpt-6.2-sol", "effort": "low", "parallel": 1, "batch_size": 60},
        "brief": {"provider": "codex-cli", "model": "gpt-6.2-sol", "effort": "high", "parallel": 6},
        "edit": {"provider": "none", "model": "none", "enabled": False},
        "overview": {"provider": "codex-cli", "model": "gpt-6.2-sol", "effort": "low"},
    },
    "anthropic": {
        "rank": {"provider": "litellm", "model": "anthropic/claude-haiku-5-5", "effort": "low", "batch_size": 60},
        "brief": {"provider": "litellm", "model": "anthropic/claude-sonnet-5-5", "effort": "medium", "parallel": 4},
        "edit": {"provider": "litellm", "model": "anthropic/claude-opus-5-5", "effort": "medium", "batch_size": 10},
        "overview": {"provider": "litellm", "model": "anthropic/claude-sonnet-5-5", "effort": "low"},
    },
    "openai": {
        "rank": {"provider": "litellm", "model": "openai/gpt-6.2-sol", "effort": "low", "batch_size": 60},
        "brief": {"provider": "litellm", "model": "openai/gpt-6.2-sol", "effort": "high", "parallel": 4},
        "edit": {"provider": "none", "model": "none", "enabled": False},
        "overview": {"provider": "litellm", "model": "openai/gpt-6.2-sol", "effort": "low"},
    },
    "gemini": {
        "rank": {"provider": "litellm", "model": f"gemini/{SET_ME}", "effort": "low", "batch_size": 60},
        "brief": {"provider": "litellm", "model": f"gemini/{SET_ME}", "effort": "medium", "parallel": 4},
        "edit": {"provider": "none", "model": "none", "enabled": False},
        "overview": {"provider": "litellm", "model": f"gemini/{SET_ME}", "effort": "low"},
    },
    "free-local": {
        "rank": {
            "provider": "litellm",
            "model": f"ollama/{SET_ME}",
            "effort": "low",
            "batch_size": 20,
            "timeout": 1800,
        },
        "brief": {
            "provider": "litellm",
            "model": f"ollama/{SET_ME}",
            "effort": "medium",
            "parallel": 1,
            "timeout": 1800,
        },
        "edit": {"provider": "none", "model": "none", "enabled": False},
        "overview": {"provider": "litellm", "model": f"ollama/{SET_ME}", "effort": "low", "timeout": 1800},
    },
    "mock": {
        "rank": {"provider": "mock", "model": "mock"},
        "brief": {"provider": "mock", "model": "mock"},
        "edit": {"provider": "mock", "model": "mock"},
        "overview": {"provider": "mock", "model": "mock"},
    },
}

PRESET_NOTES = {
    "subscription-cli": "Codex CLI (ChatGPT plan) scores and writes briefs; Claude Code CLI (Claude plan) edits. No API keys.",
    "claude-cli": "Claude Code CLI only (Claude plan). No API keys.",
    "codex-cli": "Codex CLI only (ChatGPT plan). No API keys.",
    "anthropic": "Anthropic API via LiteLLM (ANTHROPIC_API_KEY). Pay per use.",
    "openai": "OpenAI API via LiteLLM (OPENAI_API_KEY). Check the model ID with `paperbrief doctor`.",
    "gemini": "Gemini API via LiteLLM (GEMINI_API_KEY). Pick a model: `paperbrief models gemini`.",
    "free-local": "Ollama on your machine: free and private, slower. Pick an installed model: `paperbrief models ollama`.",
    "mock": "Fake answers for testing; no AI calls.",
}
