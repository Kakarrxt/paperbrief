# Models and effort

## Four steps, four choices

| Step | Calls per run | Input per call | Recommendation |
|---|---|---|---|
| `rank` | candidates ÷ `batch_size` (about 5 for 300 candidates) | about 60 titles and abstracts | Cheap and fast; effort `low`/`medium` |
| `brief` | one per selected paper (about 10–40) | one paper; full text up to `max_fulltext_chars` | Your best model you can afford; effort `medium`/`high` |
| `edit` | selected ÷ `batch_size` (about 1–4) | 10 briefs | Optional; a strong writer |
| `overview` | 1 | one line per paper | Any model |

## Providers

| Provider | Setup | Notes |
|---|---|---|
| `claude-cli` | Install [Claude Code](https://docs.anthropic.com/en/docs/claude-code) and run `claude` once to log in | Uses your Claude plan, so usage counts against its limits. If `ANTHROPIC_API_KEY` is set (also in `.env`), Claude Code uses that key and bills the API instead: leave it unset for this provider. Runs with tools disabled. `effort` → `--effort` |
| `codex-cli` | Install the [Codex CLI](https://github.com/openai/codex) and run `codex login` | Uses your ChatGPT plan. Runs read-only, in a temporary folder, with a strict JSON schema. `effort` → `model_reasoning_effort` |
| `litellm` | `pip install "paperbrief[api]"` and set the provider's key | Any [LiteLLM](https://docs.litellm.ai/docs/providers) model: `openai/…`, `anthropic/…`, `gemini/…`, `openrouter/…`, `azure/…`, `ollama/…`. `effort` → `reasoning_effort` (dropped where unsupported) |
| `mock` | none | Deterministic fake answers for testing and demos |
| `none` | none | Turns `edit` or `overview` off |

**Keys** (in `.env` or the keyring): `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`. **Ollama** needs no key; set `OLLAMA_API_BASE` if it is not on `localhost:11434`.

## Finding model IDs

- `paperbrief models` lists the presets.
- `paperbrief models openai` (or `anthropic`, `gemini`, `openrouter`) lists the chat models known to your installed LiteLLM.
- `paperbrief models ollama` lists your installed Ollama models.
- `paperbrief doctor` makes one tiny call to each configured model and reports problems.

Model IDs in the presets were current when this version was released. Providers rename models often. If `doctor` reports "not found", pick a current ID from the provider's docs.

## Fallbacks and failures

```yaml
models:
  preset: anthropic
  brief: {fallback: ["anthropic/claude-sonnet-5-5", "openai/<another-model>"]}
```

A failed call is retried once, then each fallback model is tried in order. If all fail, the paper is briefed from its abstract only. If that also fails, the digest shows the abstract with "AI brief failed".

A login or key problem stops the run at once with a clear message, and you get a failure notice.

## Local and free

```yaml
models:
  preset: free-local
  rank: {model: "ollama/<model>"}
  brief: {model: "ollama/<model>"}
  overview: {model: "ollama/<model>"}
```

Small local models score less sharply. Raise `selection.min_score` or tighten your keywords if too many papers get through.
