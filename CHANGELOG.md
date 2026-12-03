# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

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
