# Architecture

```
src/paperbrief/
  cli.py                 commands (argparse)
  config/                schema.py (pydantic, strict), loader.py (find, load, resolve presets/packs), template.yaml.j2
  sources/               feeds.py (rss, arxiv, huggingface), apis.py (rxiv, openalex, crossref, pubmed), resolve.py (one paper by ID)
  packs/*.yaml           built-in source lists per field
  pipeline/              select.py (dedupe, keyword filter), fulltext.py (legal full text), ai.py (rank, brief, edit, overview), run.py (orchestration)
  llm/                   core.py (ask, fallback, budget, usage, trace), engines.py (claude-cli, codex-cli, litellm, mock), presets.py
  render/                email/site HTML (one table-based template), Markdown, chat text, RSS
  deliver/               email (SMTP, Resend), Slack, Discord, Telegram, Markdown folder, static site
  schedule/              launchd, systemd, cron, Windows Task Scheduler
  net.py                 HTTP client, retries, per-host politeness, network wait
  store.py               seen-paper SQLite store, run lock
  secrets.py             env → keyring lookup
```

## A run

```mermaid
flowchart LR
  L[load config] --> W[wait for network]
  W --> K[lock]
  K --> F[fetch feeds]
  F --> D[dedupe and drop seen]
  D --> P[keyword filter]
  P --> A[landing-page abstracts]
  A --> R[rank]
  R --> B[brief: full text]
  B --> E[edit]
  E --> O[overview]
  O --> V[render + deliver]
  V --> M[mark seen]
```

## Design rules

- **Nothing optional can stop a run.** Failures degrade in this order: feed failure → skip that feed; scoring failure → retry, then the fallback model; brief failure → abstract only, then "brief failed"; edit or overview failure → keep the unedited briefs.
- **Hard stops are clear:** missing login or key, budget reached, or another run holding the lock.
- **Each paper is sent once:** papers are keyed by DOI, arXiv ID and normalised title. They are marked as sent only after delivery succeeds.
- **Every engine returns JSON** that matches a schema. Codex gets an OpenAI-strict copy of the schema; Claude Code uses `--json-schema`; LiteLLM gets JSON mode plus the schema in the prompt.
- **Secrets are read late and never logged.** Traces hold prompts and answers, not keys.
