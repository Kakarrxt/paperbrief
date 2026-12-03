# PaperBrief

**Daily AI briefs of new research papers from journals, arXiv, bioRxiv, PubMed and more, for any field.**

[![PyPI](https://img.shields.io/pypi/v/paperbrief?cacheSeconds=3600)](https://pypi.org/project/paperbrief/)
[![Python](https://img.shields.io/pypi/pyversions/paperbrief)](https://pypi.org/project/paperbrief/)
[![CI](https://github.com/Kakarrxt/paperbrief/actions/workflows/ci.yml/badge.svg)](https://github.com/Kakarrxt/paperbrief/actions/workflows/ci.yml)
[![License](https://img.shields.io/pypi/l/paperbrief)](LICENSE)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24792839.svg)](https://doi.org/10.5281/zenodo.24792839)

PaperBrief reads the new papers in your field every morning, picks the ones worth your time, and sends you a short, plain-language brief of each. Every brief has: what they found, why it matters to *you*, the key numbers, what is new, the limits, and an idea you could borrow. It runs on your own computer or free on GitHub Actions, with the AI provider you choose.

**Who it is for:** researchers, students, clinicians and engineers who cannot read every new paper in their field, and want the few that matter explained in plain words.

<p align="center"><img src="docs/images/hero.png" alt="PaperBrief: 1,047 new papers today, 120 pass the keyword filter, 6 are worth your time, and the digest that briefs them" width="900"></p>

The numbers and the digest are from a real run on 3 December 2026 (ML pack, Claude Code). To see a full digest without an account: `pip install paperbrief && paperbrief demo --open`, or [open the sample digest in your browser](https://kakarrxt.github.io/paperbrief/sample-digest.html).

```
journals + preprints → new papers → keyword filter → AI score 0-10 → AI brief per paper → optional AI editor
                                                                     → email / Slack / Discord / Telegram / Markdown / web page
```

- **Any field.** 12 ready source packs (biomed, cancer, computational pathology, neuroscience, ML, CS, chemistry, physics, earth, social science, economics, psychology). Add any journal by name, any RSS feed, OpenAlex topics, PubMed searches, arXiv categories and preprint servers.
- **Your choice of AI for each step.** Claude Code or Codex CLI use your subscription, with no API key. Or use OpenAI, Anthropic, Gemini, OpenRouter, or Ollama (free and local) through LiteLLM. Pick the model and effort per step.
- **Briefs for you, not a generic abstract.** They are grounded in your profile, use the full text when the paper is legally open, and are honest about weak evidence.
- **Runs itself.** Schedules for macOS, Linux, Windows or GitHub Actions, with safe retries, budgets and catch-up after a missed day.
- **Private by design.** No server and no telemetry. Keys and history stay on your machine or in your own repo; your profile and the papers go only to the AI provider you choose.

---

## Contents

1. [Quick start (5 minutes)](#quick-start-5-minutes)
2. [Choose how to set up](#choose-how-to-set-up)
3. [Choose your AI](#choose-your-ai)
4. [Choose your sources](#choose-your-sources)
5. [Choose when it runs](#choose-when-it-runs)
6. [Choose where it goes](#choose-where-it-goes)
7. [Commands](#commands)
8. [How it works](#how-it-works)
9. [Safety, privacy and costs](#safety-privacy-and-costs)
10. [Troubleshooting](#troubleshooting)
11. [Contributing](#contributing) · [Roadmap](docs/roadmap.md) · [Stability](docs/stability.md) · [License](#license)

---

## Quick start (5 minutes)

```bash
pipx install "paperbrief[all]"          # or: pip install "paperbrief[all]"
paperbrief demo --open                   # a sample digest, offline: no account, nothing sent
mkdir ~/paperbrief-config && cd ~/paperbrief-config
paperbrief init                          # a few questions; offers the AI providers that work on this computer
# edit profile.md: describe your research in plain words
paperbrief doctor                        # checks config, secrets and AI login
paperbrief preview                       # full run, sends nothing; then: paperbrief open
paperbrief schedule install              # runs every scheduled day from now on
```

> **macOS:** keep the config folder outside `Documents`, `Desktop` and `Downloads`. macOS blocks background jobs in those folders until you click "Allow".

Optional extras:
- `[api]` adds LiteLLM (OpenAI, Anthropic, Gemini, Ollama, …).
- `[pdf]` reads open PDFs (PyMuPDF, AGPL-3.0: fine for personal use; see [licences](docs/privacy-and-terms.md#licences-of-optional-parts)).
- `[keyring]` stores secrets in the OS keyring.
- `[all]` installs all three.

## Choose how to set up

Every setup path writes the same file, `paperbrief.yaml`, which you can edit by hand at any time. Every option is commented in the file and explained in [docs/configuration.md](docs/configuration.md).

| Path | Command | Best for |
|---|---|---|
| Guided questions | `paperbrief init` | Most people |
| Let the AI draft it | `paperbrief init --ai "I study X with Y methods" --seeds 10.1038/... 2401.01234` | A fast start. The AI writes your profile, keywords and pack choice from your words and a few papers you like; you review the result |
| No questions | `paperbrief init --non-interactive --preset claude-cli --packs ml,cs` | Scripts and servers |
| Copy an example | From a clone of this repository: `cp examples/paperbrief.ml.yaml paperbrief.yaml && cp examples/profile-ml.md .` (also biomed, physics, social-science) | People who like editing YAML |
| GitHub Actions | copy [`templates/github-actions/paperbrief.yml`](templates/github-actions/paperbrief.yml) | When no computer can stay on |
| Docker | `docker run --rm -v "$PWD:/config" ghcr.io/kakarrxt/paperbrief` (the folder must be writable; use an API preset, the image has no Claude Code or Codex CLI) | Servers |

Any AI assistant (Claude Code, Codex, ChatGPT, …) can edit `paperbrief.yaml` and `profile.md` for you. Point it at [docs/setup-with-ai.md](docs/setup-with-ai.md), which gives it the rules.

## Choose your AI

PaperBrief has four AI steps. Each can use a different provider, model and effort:

| Step | Job | Typical choice |
|---|---|---|
| `rank` | Score every candidate 0–10 against your profile (batches of 60) | A cheap, fast model, effort `low`/`medium` |
| `brief` | Write one brief per selected paper (full text when open) | Your best affordable model, effort `medium`/`high` |
| `edit` (optional) | Rewrite all briefs for plain, consistent reading | A strong writer, or `none` |
| `overview` (optional) | Write "Today at a glance" and "Start with" | Any model |

**Presets** fill all four steps, and you can override any step in the file. `paperbrief models` lists the presets; `paperbrief models <provider>` lists that provider's model IDs.

| Preset | Steps | Needs |
|---|---|---|
| `subscription-cli` | Codex scores and briefs, Claude Code edits | Logged-in [Claude Code](https://docs.anthropic.com/en/docs/claude-code) and [Codex CLI](https://github.com/openai/codex); no API keys |
| `claude-cli` | Claude Code for everything | Claude Code login |
| `codex-cli` | Codex for everything | Codex login |
| `anthropic` | Haiku scores, Sonnet briefs, Opus edits | `ANTHROPIC_API_KEY` |
| `openai` | OpenAI models | `OPENAI_API_KEY` |
| `gemini` | Gemini models (you pick the model) | `GEMINI_API_KEY` |
| `free-local` | [Ollama](https://ollama.com) on your machine (you pick an installed model) | Nothing: free, private, slower |
| `mock` | Fake answers | Testing |

```yaml
models:
  preset: anthropic
  brief: {model: "anthropic/claude-opus-5-5", effort: high, parallel: 4, fallback: ["anthropic/claude-sonnet-5-5"]}
  edit: {provider: none}
```

`effort` is `low`, `medium` or `high`. It maps to each provider's own setting: Claude Code `--effort`, Codex `model_reasoning_effort`, LiteLLM `reasoning_effort`.

Model names change often. `paperbrief doctor` checks yours by making one tiny test call per model. Details: [docs/models-and-effort.md](docs/models-and-effort.md).

## Choose your sources

```yaml
sources:
  packs: [biomed, ml]                          # paperbrief packs lists all 12
  journals: ["Nature Physics", "0002-8282"]    # any journal by name or ISSN (via Crossref)
  feeds:
    - {name: My lab blog, type: rss, url: "https://example.org/feed.xml"}
    - {name: CRISPR in PubMed, type: pubmed, query: "CRISPR screen[Title/Abstract]"}
    - {name: GNN papers, type: openalex, query: "graph neural network"}
    - {name: PsyArXiv, type: crossref, prefix: "10.31234", filter: true}
  disable: ["JMLR"]
```

**Feed types:** `rss`, `arxiv`, `rxiv` (bioRxiv/medRxiv), `huggingface`, `openalex`, `crossref` (journal ISSN, name or DOI prefix), `pubmed`.

**High-volume feeds** (`filter: true`) pass through the keyword filter first, so the AI only scores papers near your interests.

See [docs/sources-and-packs.md](docs/sources-and-packs.md). `paperbrief sources check` tests every pack URL.

## Choose when it runs

```yaml
schedule:
  days: [mon, tue, wed, thu, fri]   # or all seven, or any list
  times: ["07:00"]                  # one or more, 24-hour, this machine's time
  frequency: daily                  # or weekly (a weekly round-up on weekly_day)
  weekly_day: fri
  catch_up: true                    # each feed resumes from its own last good fetch
  backend: auto                     # launchd (macOS), systemd or cron (Linux), windows, github-actions
```

Manage it with `paperbrief schedule install | status | show | remove`.

The computer must be on and logged in at run time. A run missed while the computer was asleep runs when it wakes. Details and GitHub Actions setup: [docs/scheduling.md](docs/scheduling.md).

## Choose where it goes

Turn on any number of channels:

| Channel | Setup |
|---|---|
| Email (SMTP) | Presets for Gmail and Outlook, or any server. Use an **app password**, stored as `PAPERBRIEF_SMTP_PASSWORD`. Tip: send from a separate low-value account |
| Email (Resend API) | `RESEND_API_KEY` |
| Slack / Discord | An incoming webhook URL, stored as a secret |
| Telegram | A bot token and a chat ID |
| Markdown | A folder of dated notes with `save` checkboxes (works with Obsidian) |
| Web page + RSS | A static site folder you can publish with GitHub Pages |

The email is built to read well on phones and in Outlook. It has an overview, a contents list, colour-coded sections and one card per paper. Details: [docs/delivery.md](docs/delivery.md).

## Commands

| Command | What it does |
|---|---|
| `paperbrief demo [--open]` | Write a sample digest from bundled data: no network, no account |
| `paperbrief init [--preset P] [--model M] [--ai "..."]` | Create `paperbrief.yaml`, `profile.md`, `.env` and `.gitignore` |
| `paperbrief doctor [--feeds] [--no-ai]` | Check config, secrets and AI logins (one tiny call per model), with advice; `--feeds` also tests every source |
| `paperbrief preview` | A full run that sends nothing and remembers nothing; writes the HTML preview |
| `paperbrief open` | Open the newest digest or preview in the browser |
| `paperbrief run [--force] [--dry-run] [--since DATE]` | The real run (what the scheduler calls) |
| `paperbrief add <DOI \| arXiv ID \| "title:words">… [--file F]` | Brief specific papers now, for example ones a colleague shared |
| `paperbrief packs` / `sources list\|check` | See the packs; test their feeds |
| `paperbrief models [provider]` | List the presets, or a provider's model IDs |
| `paperbrief cost` | Estimate AI usage per run |
| `paperbrief config` | Print the fully resolved config |
| `paperbrief schedule install\|status\|show\|remove` | Manage the OS schedule |
| `paperbrief secret set\|check\|delete NAME` / `secret list` | Manage secrets in the OS keyring; `list` shows which ones the config needs and where each is found |

## How it works

1. **Fetch** every feed in parallel, each from its own last good fetch. One failing feed never stops a run, and it catches up once it works again, as far as the source allows (date-based APIs can look back; RSS and arXiv feeds list only recent items). arXiv is fetched politely: one request at a time, 3 seconds apart.
2. **Drop papers already handled.** A local store keys papers by DOI, arXiv ID and title, so a preprint and its journal version count once. Papers held from an earlier run come back here.
3. **Keyword filter** the high-volume feeds, with no AI: your keywords, followed authors and excluded words.
4. **Score** each candidate 0–10 with the `rank` model. Keep scores at or above `selection.min_score`.
5. **Brief** each kept paper with the `brief` model.
   - It uses legal open full text when available (arXiv, bioRxiv, open journal pages, Unpaywall), else the abstract.
   - The brief says which one it used.
6. **Edit and overview** (optional): plain, consistent wording and a "Today at a glance".
7. **Deliver.** The digest is saved to an outbox, then sent to each channel on its own. A channel that fails is sent again by the next runs; a channel that worked is not sent again. Delivery is at least once: a crash right after a service accepted a message can repeat it.

Every AI call is traced in `paperbrief-data/logs/trace/<run>/` (model, tokens, time; prompts only if you turn that on). The digest footer shows that run's AI usage. Architecture: [docs/architecture.md](docs/architecture.md).

## Safety, privacy and costs

- **Secrets** live in `.env` (git-ignored), your shell environment or the OS keyring. Never in `paperbrief.yaml`.
- **What leaves your machine:** paper titles and abstracts (and open full text), plus your profile, go to the AI provider you chose, and the digest goes to the channels you turn on. Nothing goes anywhere else. Use `free-local` to keep the AI on your machine.
- **Good citizen:**
  - only legal open-access full text;
  - digests hold summaries and links; when a brief fails, the digest shows the paper's abstract instead;
  - arXiv and NCBI rate limits are respected;
  - set `PAPERBRIEF_CONTACT_EMAIL` so APIs can reach you.
- **Costs:** `paperbrief cost` estimates usage per run. `budget:` sets caps on calls, tokens and dollars; each call is reserved before it starts, so parallel calls cannot pass the call cap. A run that hits a cap stops cleanly, sends what it has, and holds unscored papers for the next run. Claude Code and Codex costs are shown as "API-equivalent": your subscription is not billed per call.
- **Fail-safes:**
  - a run lock, so two runs never overlap;
  - a wait for the network after wake-up, then retries with backoff;
  - fallback models, then abstract-only briefs;
  - no email on empty days (unless you ask for one);
  - failure notices, and an outbox that retries only the channel that failed;
  - per-feed catch-up after missed days or failed feeds;
  - the Claude Code and Codex CLIs get a minimal environment, never your other secrets.

AI briefs can be wrong. Check the paper before you rely on a claim. See [docs/privacy-and-terms.md](docs/privacy-and-terms.md).

## Troubleshooting

| Problem | Fix |
|---|---|
| `No config found` | Run in the folder with `paperbrief.yaml`, pass `--config`, or set `PAPERBRIEF_CONFIG` |
| `models.X.model is not set` | Pick a model: `paperbrief models ollama` (or `gemini`) |
| "not logged in" | Run `claude` (log in) or `codex login`; for API keys, check `.env` |
| Email login failed | Use an app password, not your normal password; check `smtp_preset` |
| Scheduled run never happens | Run `paperbrief schedule status`. On macOS, move the folder out of Documents and keep the Mac awake |
| Too many or too few papers | Raise or lower `selection.min_score`; tune `interests.keywords` |

More: [docs/troubleshooting.md](docs/troubleshooting.md) and [docs/faq.md](docs/faq.md).

## Contributing

New source packs, providers, delivery channels and fixes are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues as described in [SECURITY.md](SECURITY.md).

## Related projects

PaperBrief builds on ideas from [zotero-arxiv-daily](https://github.com/TideDra/zotero-arxiv-daily), [ArxivDigest](https://github.com/AutoLLM/ArxivDigest), [gpt_paper_assistant](https://github.com/tatsu-lab/gpt_paper_assistant), Scholar Inbox and [PaperQA2](https://github.com/Future-House/paper-qa).

What PaperBrief adds:
- journals and preprints from every field in one digest;
- legal full-text reading;
- briefs grounded in your own work, with a cross-field "ideas to borrow" section;
- a separate choice of AI for each step;
- simple self-hosting.

## License

[Apache-2.0](LICENSE). If PaperBrief helps your research, you can cite it with [CITATION.cff](CITATION.cff). Thank you to arXiv for use of its open access interoperability.
