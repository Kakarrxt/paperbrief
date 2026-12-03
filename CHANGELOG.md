# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.2] - 2026-12-03

### Fixed
- A feed whose host does not resolve fails at once. Before, it was retried for 2 minutes.
- A run with nothing to send says why: no new papers, no keyword match, or nothing reached `selection.min_score`.
- A scoring batch that fails twice is skipped; the other batches still count. Before, it stopped the run. If every batch fails, the run still reports the failure.
- The run lock is taken atomically, so two runs started at the same moment cannot both run.
- Discord and Telegram messages are split without empty or oversized parts.

### Changed
- README: PyPI, Python, CI, license and download badges, a screenshot of a digest, and who PaperBrief is for.
- Package metadata: Python 3.10-3.13 and OS classifiers, more keywords, links to the docs and releases.

## [0.1.1] - 2026-12-03

### Fixed
- Keyword matches now rank before papers from feeds without the keyword filter. Before, a journal feed with many items (JMLR lists 244) could fill `max_candidates`, so keyword-matched papers never reached the AI.
- RSS entries dated before the run window are dropped. Year-only and month-only dates are kept.
- Papers that match a keyword or author but do not fit under `max_candidates` stay unseen and compete again in the next run. Before, they were marked seen without being scored.
- `init` exits with a hint instead of a traceback when input is closed (scripts, pipes, CI).
- `init --packs` rejects unknown packs; the guided prompt names the packs it skips.
- `preview` prints the file it wrote, or says that nothing was written.
- `add` writes its own preview (`<date> added.html`) and no longer replaces the daily preview or the site page.
- `models claude-cli` and `models codex-cli` list the models the presets use, instead of asking for the LiteLLM extra.

### Changed
- A release tag now publishes to TestPyPI, PyPI, GitHub Releases and the GitHub Container Registry (`ghcr.io/kakarrxt/paperbrief`).
- The package version has one source: `src/paperbrief/__init__.py`.
- Dependabot groups updates into one pull request per ecosystem each month.

## [0.1.0] - 2026-12-03

### Added
- **Sources:** daily digest pipeline over RSS, arXiv, bioRxiv/medRxiv, Hugging Face trending, OpenAlex, Crossref (journals by ISSN or name, DOI prefixes) and PubMed. Twelve field packs.
- **AI steps:** keyword filter, then AI scoring, briefs (legal open full text when available), an optional editor pass and an overview.
- **Engines:** Claude Code CLI, Codex CLI, LiteLLM (OpenAI, Anthropic, Gemini, OpenRouter, Ollama, …) and a mock engine.
  - Model, effort, timeout, parallelism and fallbacks are set per step.
  - Presets fill all steps at once.
- **Delivery:** email (SMTP presets or Resend), Slack, Discord, Telegram, a Markdown folder with save checkboxes, and a static site with RSS.
- **Scheduling:** launchd, systemd, cron, Windows Task Scheduler, and a GitHub Actions template.
- **Commands:** `init` (guided, AI-drafted or non-interactive), `doctor`, `preview`, `run`, `add`, `sources`, `packs`, `models`, `cost`, `config`, `schedule`, `secret`.
- **Fail-safes:** run lock, network wait, retries, per-feed isolation, fallback models, budget caps, abstract-only fallback, papers marked as sent only after delivery, catch-up after missed days, failure notices.
- **Logging:** a trace of every AI call, and AI usage in each digest footer.
