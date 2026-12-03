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
  deliver/               email (SMTP, Resend), Slack, Discord, Telegram, Markdown folder, static site, outbox send and retry
  schedule/              launchd, systemd, cron, Windows Task Scheduler
  net.py                 HTTP client, retries, per-host politeness, network wait
  store.py               run state in SQLite (seen papers, feed checkpoints, held papers, outbox), run lock
  secrets.py             env → keyring lookup, log scrubbing
  data/                  env.example, sample_digest.json (for `paperbrief demo`)
```

## A run

```mermaid
flowchart LR
  L[load config] --> K[lock]
  K --> W[wait for network]
  W --> X[send waiting digests from the outbox]
  X --> F[fetch feeds in parallel, each from its checkpoint]
  F --> D[add held papers, dedupe, drop seen]
  D --> P[keyword filter]
  P --> A[landing-page abstracts]
  A --> R[rank]
  R --> B[brief: full text]
  B --> E[edit]
  E --> O[overview]
  O --> V[render, save to outbox, send each channel]
  V --> M[mark seen, hold the rest, move feed checkpoints]
```

## Run state

One SQLite file, `paperbrief-data/state/seen.sqlite`, per config:

| Table | Holds | Rule |
|---|---|---|
| `seen` | Keys (DOI, arXiv ID, title hash) of papers already handled | A paper is never offered twice |
| `feed_state` | Each feed's last good fetch, failure streak and last error | A failed feed keeps its date; 3 failures in a row add a note to the digest |
| `pending` | Keyword-matched papers that did not fit, or were not scored | Offered again for 14 days or 5 runs |
| `outbox` | Each written digest, the channels still to send, where each was meant to go, parts of split messages already sent | Retried by each run (also on days off) for 10 days; a channel that changed destination is dropped; a missing secret waits; a dropped digest is saved as an HTML file |
| `meta` | `last_success` (the day of the last fully delivered run) and `owner` (the config file name that owns the folder) | `last_success` seeds feed checkpoints once when an older file is upgraded |

The tables are created when the file opens, so a state file from an older version upgrades in place.

## Design rules

- **Nothing optional can stop a run.** Failures degrade in this order: feed failure → skip that feed; scoring failure → retry, then the fallback model; brief failure → abstract only, then "brief failed"; edit or overview failure → keep the unedited briefs.
- **Hard stops are clear:** missing login or key, budget reached, or another run holding the lock.
- **Each paper is sent once:** papers are keyed by DOI, arXiv ID and normalised title. A digest's papers are marked seen in the same transaction that saves the digest to the outbox, so a crash after that point cannot send them again in a new digest, and a failed channel is retried from the outbox.
- **Every engine returns JSON** that matches a schema. Codex gets an OpenAI-strict copy of the schema; Claude Code uses `--json-schema`; LiteLLM gets JSON mode plus the schema in the prompt.
- **Secrets are read late and never logged.** Log lines and failure notices are scrubbed of URL query strings and secret values. Traces hold call metadata unless `storage.trace_content` is on. The CLI engines get a minimal environment.
