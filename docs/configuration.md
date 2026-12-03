# Configuration reference

PaperBrief reads one file, `paperbrief.yaml`. It looks for it in this order:

1. `--config PATH`
2. the `PAPERBRIEF_CONFIG` environment variable
3. `./paperbrief.yaml`
4. `~/.config/paperbrief/paperbrief.yaml`

Secrets never go in this file. Put them in a `.env` file next to it (loaded automatically), in your environment, or in the OS keyring (`paperbrief secret set NAME`).

Unknown keys are errors, so typos are caught. Leaving a key empty means "use the default". `paperbrief config` prints the fully resolved file, with presets applied.

## `profile`

| Key | Default | Meaning |
|---|---|---|
| `description` | `""` | Your research in plain words, written inline |
| `description_file` | none | A file with your description (written by `init`: `profile.md`). Joined after `description` |
| `reader_level` | `researcher` | `student`, `researcher`, `clinician` or `general`. Sets how much the brief explains |
| `language` | `English` | The language the briefs are written in |

A good profile says what you work on, which methods and questions you care about, what you want to learn from other fields, and what you do **not** need.

## `interests` (keyword filter; no AI)

The filter applies to feeds with `filter: true` (high-volume sources). Other feeds always go to the AI scorer.

| Key | Default | Meaning |
|---|---|---|
| `keywords` | `{}` | Topic groups: `name: {weight, terms: [...]}`. A term in the title scores `weight × title_weight`; in the abstract, `weight × 1` |
| `authors` | `[]` | Full names. A matching author adds `author_boost` |
| `author_boost` | `4` | |
| `exclude` | `[]` | A title containing one of these subtracts `exclude_penalty` |
| `exclude_penalty` | `4` | |
| `title_weight` | `2` | |
| `min_keyword_score` | `2` | A filtered paper needs at least this score. Lower it to get more candidates |
| `max_candidates` | `300` | The most papers sent to the AI scorer per run |

Matching ignores case. The exception is short all-caps terms (5 letters or fewer, such as `WSI` or `GWAS`), which match case exactly. With no keyword terms and no authors, nothing is filtered out.

## `sources`

| Key | Meaning |
|---|---|
| `packs` | Built-in source lists (`paperbrief packs`) |
| `journals` | Journal names or ISSNs, resolved through Crossref |
| `feeds` | Your own feeds; see below |
| `disable` | Feed names (from packs) to drop |

**Feed fields:**
- `name` (required) and `type`: `rss`, `arxiv`, `rxiv`, `huggingface`, `openalex`, `crossref` or `pubmed`.
- `filter`: send the feed through the keyword filter. Default: `true` for arXiv, bioRxiv/medRxiv, OpenAlex and PubMed; `false` for the others.

| Type | Fields |
|---|---|
| `rss` | `url`, `skip_url_contains` (list), `venue` |
| `arxiv` | `categories` (for example `[cs.LG, stat.ML]`) or `url` |
| `rxiv` | `server` (`biorxiv` or `medrxiv`), `categories` (lowercase subject names), `overlap_days` |
| `huggingface` | `min_upvotes`, `top` |
| `openalex` | `query` (search text), `filters` (raw OpenAlex filters, e.g. `primary_topic.field.id:17`), `overlap_days` |
| `crossref` | One of `issn`, `query` (a journal name) or `prefix` (a DOI prefix, e.g. `10.31234` for PsyArXiv); `venue`, `overlap_days` |
| `pubmed` | `query` (PubMed search syntax), `overlap_days` |

Optional environment variables:
- `OPENALEX_API_KEY` and `NCBI_API_KEY` raise rate limits.
- `PAPERBRIEF_CONTACT_EMAIL` is sent as a polite contact to Crossref, OpenAlex and Unpaywall.

## `selection`

| Key | Default | Meaning |
|---|---|---|
| `min_score` | `8` | AI score (0–10) needed to make the digest. `7` gives more papers, `9` only the best |
| `max_papers` | `0` | Cap on papers per digest (`0` = no cap). The highest scores win |
| `top_picks` | `5` | Papers shown first, in "Top picks" |

## `models`

`preset` fills all four stages: `rank`, `brief`, `edit` and `overview`. Any stage you write overrides the preset key by key.

| Stage key | Default | Meaning |
|---|---|---|
| `provider` | from the preset | `litellm`, `claude-cli`, `codex-cli`, `mock` or `none` |
| `model` | from the preset | A LiteLLM ID such as `anthropic/claude-sonnet-5-5`, `openai/…`, `gemini/…` or `ollama/…`; or the model name for the CLIs |
| `effort` | `medium` | `low`, `medium` or `high` |
| `timeout` | `600` | Seconds per call |
| `parallel` | `4` | Calls at once (used by `brief`) |
| `batch_size` | `60` | Papers per call (used by `rank` and `edit`) |
| `fallback` | `[]` | Other models to try, in order, after a failure |
| `enabled` | `true` | `false` (or `provider: none`) skips `edit` or `overview` |
| `max_tokens` | none | Output cap (LiteLLM only) |

`rank` and `brief` are required. See [models-and-effort.md](models-and-effort.md).

## `brief`

| Key | Default | Meaning |
|---|---|---|
| `length` | `standard` | `short`, `standard` or `detailed` |
| `full_text` | `true` | Read legal open full text when available |
| `max_fulltext_chars` | `60000` | About 15k tokens per paper |
| `sections` | all `true` | `plain_summary`, `why_for_you`, `why_in_general`, `key_findings`, `novelty`, `how_they_did_it`, `limits`, `ideas_to_borrow` |

## `budget`

Hard caps per run: `max_calls`, `max_tokens`, `max_usd` (`0` = no cap; `max_usd` only works with providers that report cost). At a cap, scoring stops, unbriefed papers keep their abstract, and the digest is still sent.

## `schedule`

| Key | Default | Meaning |
|---|---|---|
| `days` | all seven | Run days: `mon`–`sun` |
| `times` | `["07:00"]` | One or more `HH:MM` times, in this machine's local time |
| `frequency` | `daily` | `weekly` runs only on `weekly_day` and covers 7 days |
| `weekly_day` | `fri` | |
| `catch_up` | `true` | Fetch from the last successful run, not just the last day |
| `backend` | `auto` | `launchd`, `systemd`, `cron`, `windows` or `github-actions` |

`paperbrief run` exits early on a day that is not scheduled; `--force` overrides that.

## `delivery`

| Channel | Keys |
|---|---|
| `email` | `enabled`, `method` (`smtp`/`resend`), `smtp_preset` (`gmail`/`outlook`/`custom`), `host`, `port`, `username`, `sender`, `to` (list), `password_env` (default `PAPERBRIEF_SMTP_PASSWORD`), `resend_key_env` |
| `slack`, `discord` | `enabled`, `url_env` (the name of the secret holding the webhook URL) |
| `telegram` | `enabled`, `token_env`, `chat_id_env` |
| `markdown` | `enabled` (default `true`), `folder`, `save_checkboxes` |
| `site` | `enabled`, `folder`, `title`, `rss`, `base_url` |
| `send_empty` | `false`: on days with no papers, nothing is sent |
| `notify_on_failure` | `true`: a short notice goes to email or chat when a run fails |

## `network` and `storage`

| Key | Default | Meaning |
|---|---|---|
| `network.contact_email_env` | `PAPERBRIEF_CONTACT_EMAIL` | |
| `network.wait_minutes` | `180` | How long to wait for the network after wake-up |
| `network.timeout` | `60` | HTTP timeout in seconds |
| `storage.data_dir` | `paperbrief-data` | Seen-store, logs, traces and previews (relative to the config) |
| `storage.trace_keep_days` | `14` | Days to keep AI traces (prompts include paper text); `0` keeps none |

## Prompts

To change how the AI scores or writes, copy any file from `src/paperbrief/prompts/` into a `prompts/` folder next to your config and edit it. Your copy wins.

The placeholders `{{PROFILE}}`, `{{LEVEL}}`, `{{LANGUAGE}}`, `{{LENGTH}}`, `{{GROUPS}}` and `{{FIELDS}}` are filled in automatically.
