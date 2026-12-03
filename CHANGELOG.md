# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.0.1] - 2026-12-04

Fixes from the final review of 1.0.0. Only behaviour that was broken in normal use is changed.

### Fixed
- RSS feeds keep a one-day overlap (`overlap_days`, as the API feeds do). East of UTC, items dated the day before the last run were dropped for good.
- cron schedules set `PATH`, so scheduled runs find `claude` and `codex`.
- Codex: an abstract that mentions "401" or "login" no longer turns a failed call into a "not logged in" stop; the fallback models now run.
- A CLI timeout no longer writes the system prompt (with your profile) into the trace and log.
- A stage that sets a model but no provider, with no preset, is a config error. It used to run the mock engine and send fake briefs.
- When no scoring answer gives a usable score, the run fails (exit 1) and holds the papers, instead of reporting a quiet day.
- A config with no sources fails with a clear message in `run`, `preview` and `doctor`, instead of crashing.
- A webhook URL with its own query string (for example Discord `?thread_id=`) is masked in errors, the state file and notices.

### Changed
- Docs: a failed digest is retried at the next scheduled run (or at once with `paperbrief run`), not on days off; Claude Code bills `ANTHROPIC_API_KEY` when it is set.
- README: the downloads badge is removed until download counts exist.

## [1.0.0] - 2026-12-04

The first stable release. It has the same code as 1.0.0rc1; see [docs/stability.md](docs/stability.md) for what 1.x keeps stable.

### Fixed
- Dependencies are capped below their next major version (`httpx<1`, `pydantic<3`, and so on). With `pip install --pre`, 1.0.0rc1 could get a development build of httpx 1.0 and fail at start.

### Changed
- Development status is Production/Stable.
- The GitHub Actions template installs `paperbrief>=1,<2`.
- Docker images also get the tags `1.0` and `1`.
- The docs have a home page for GitHub Pages.

## [1.0.0rc1] - 2026-12-04

Release candidate for 1.0.0. Install it with `pip install --pre paperbrief` or `pip install paperbrief==1.0.0rc1`. See [docs/stability.md](docs/stability.md) for what 1.x keeps stable.

### Added
- Run state per feed and per channel. Each feed keeps its own checkpoint, so a feed that fails catches up once it works again (up to 30 days back). Keyword-matched papers that do not fit in a run, or are not scored, are held and offered again for 14 days or 5 runs. A written digest is saved to an outbox; each later run sends it only to the channels that still need it, for 10 days. Older state files upgrade in place.
- A feed that fails 3 runs in a row is named in the digest.
- `paperbrief demo`: a sample digest from bundled data (6 real arXiv papers), offline and with no account.
- `paperbrief open`: open the newest digest or preview.
- `paperbrief secret list` (which secrets the config needs, and where each is found) and `secret delete`.
- `init` marks which presets work on this computer and picks one that does; `init --model` sets every step's model, also for `init --ai`.
- `doctor` gives advice: no sources, the example profile text, filtered feeds without keywords, missing API keys.
- Pagination for Crossref, OpenAlex and PubMed, with a per-feed `max_items` cap (default 1000) that is reported when reached.
- `storage.trace_content` (default `false`) to keep prompts and answers in traces.
- A Windows CI job; docs on stability and deprecation (`docs/stability.md`) and on catch-up per feed type.

### Changed
- Feeds are fetched in parallel (8 at a time); per-host limits stay, with new gaps for Crossref, OpenAlex and bioRxiv.
- `selection.max_papers` defaults to 20 (was no cap); a first run looks back 7 days.
- AI traces hold only metadata (model, time, tokens, error) unless `storage.trace_content` is on.
- The console shows a summary; per-feed and progress lines go to the log file (`-v` shows them).
- Each config gets its own schedule; a second config no longer replaces the first one's job.
- A second digest on the same day gets its own HTML copy and site page. `preview` writes `<day> preview.html`.
- Example configs have their own field profiles and keywords.
- Claude Code costs are labelled "API-equivalent".

### Fixed (from the fourth external review)
- Holding a selected paper until its digest is queued no longer uses up one of its five tries.
- Queued digests belong to the config file name; configs sharing a folder never send or expire each other's. `data_dir: paperbrief-data`, as 0.x wrote it, counts as the default.
- An expired digest is removed only after its file is saved. A destination learned at retry time is bound at once, so the rest of a split message goes to the same place. Each send uses the destination resolved for that attempt.
- `add` reports an error when no paper could be scored. Non-finite scores and first briefs with wrong field types are rejected.
- Markdown values cannot start a heading or a list. Old systemd lines that are comments or other keys are ignored; old Windows tasks are found through their XML, in any language.
- The Actions template works with older installs, stages only PaperBrief's files, and keeps undelivered digests.

### Fixed (from the third external review)
- Selected papers are held before the feed checkpoint moves, so a crash before the outbox entry cannot lose them.
- State folders: the first config file to run owns `paperbrief-data` (recorded by file name, so moving the folder keeps it); other configs get `paperbrief-data-<file name>`. Nothing is copied between profiles.
- A missing secret at retry time keeps the digest queued; each channel's destination is resolved once per attempt and used for both the check and the send; email destinations include the server.
- A digest dropped after 10 days is saved as `<id> undelivered.html` and its papers stay seen; days off check the outbox under the run lock and report drops.
- When every feed fails, papers held from earlier runs are still briefed and sent.
- A paper with no usable score stays unscored and is held; edited briefs with wrong field types are ignored; malformed ids are skipped.
- Old systemd units and Windows tasks are removed only when their command runs exactly this config.
- `Retry-After` in the old asctime form and `NaN` no longer break a request. An outbox from a development build is set aside instead of failing.
- The Windows lock test no longer reads the locked file. Lock errors other than contention are reported as such.

### Fixed (from the second external review)
- The run lock is an OS file lock: released when a run ends, even after a crash, with no stale-lock race (and no 6-hour wait on Windows).
- The first run after upgrading from 0.1.x gives every feed the old catch-up date, also a feed that fails on that run. Titles seen by 0.1.x are still recognised.
- A queued digest is sent only to the destination it was written for (hashed recipients, webhook or bot), and only by the config that wrote it. Configs in one folder get their own state (`paperbrief-data-<name>`), started from a copy.
- Held papers, rejected papers and feed checkpoints are saved before sending, so a crash while sending loses nothing. Split chat messages resume at the part that failed; when the mail server refuses some recipients, only those are retried.
- Queued digests are kept 10 days and are sent on days off too, so weekly schedules get a retry. A dropped digest is an error and frees its papers. Local-only setups no longer queue anything.
- A total outage counts toward each feed's failure streak. A web page served instead of a feed counts as a failure. Two feeds with one name are renamed.
- Malformed AI answers from the editor, overview or scorer are skipped instead of stopping the run.
- `schedule install` and `remove` clean up 0.x systemd units and Windows tasks for old times.
- `Retry-After` dates and zero are honoured; PubMed reports its 9,999-id search limit; Unpaywall requests are spaced.
- A preview reads held papers without changing them.
- One failing chat channel no longer stops the other channels; a failed channel no longer makes the others send twice.
- `add` takes the run lock and marks papers seen only through the outbox.
- Parallel AI calls can no longer pass `budget.max_calls`; an auth or budget error stops the remaining briefs.
- `slack: {enabled: true}` or `discord: {enabled: true}` written by hand now uses the default secret name.
- `network.contact_email_env` is now used; PubMed requests identify the tool and contact, as NCBI asks; `Retry-After` is honoured.
- `sources check` and `doctor --feeds` count the last 30 days, so date-based APIs no longer show 0.
- Files are read and written as UTF-8 on every OS. On Windows, the run lock no longer sends CTRL+C to check a process.

### Security
- A host that does not resolve is refused by the public-address check (fail closed); the remaining DNS-rebinding window is documented.
- The Markdown digest also escapes backslashes, backticks, `*` and `_`; IPv6 links stay valid.
- `add` and `init --ai` scrub errors; `secret list` includes the keys of fallback models.
- The Actions template reads the state and Markdown folders from the config, saves state after cancelled runs too, and rebases before pushing.
- URLs from feed or paper text (landing pages, open PDFs, Unpaywall links) are fetched only if they, and every redirect, resolve to public addresses.
- Every secret value PaperBrief has read (also keyring-only ones) is masked in logs, traces, failure notices and command output.
- Feed and AI text in the Markdown digest is escaped.
- `init` adds `.env` to an existing `.gitignore`.
- The Docker base image is pinned by digest, and CI runs the image with a mounted `/config`.
- The Claude Code and Codex CLIs get a minimal environment, not every secret in yours (`PAPERBRIEF_PASS_ENV` adds names).
- Feed URLs must be http or https, and digest links from feed text are kept only if they are http or https.
- Discord messages cannot ping anyone, and Slack text is escaped.
- GitHub Actions are pinned by commit; the gitleaks download is checksum-checked; the image ships with an SBOM and provenance.
- LiteLLM is capped below 2.0.

## [0.1.3] - 2026-12-03

### Security
- SMTP now verifies the server certificate and hostname before login (both SSL and STARTTLS).
- Logs, tracebacks and failure notices no longer contain API keys: URL query strings are removed and secret values are masked.

### Fixed
- A run where every feed fails now exits with an error and sends the failure notice, instead of reporting "no new papers".
- A config named with `--config` or `PAPERBRIEF_CONFIG` must exist; PaperBrief no longer falls back to another config.
- `schedule install|remove` for cron stops, with the crontab unchanged, when it cannot read the crontab.
- The run lock records its owner. It holds only while that process is a running PaperBrief (so a reused PID after a reboot does not block runs); a live run is never taken over, and a run removes only its own lock.
- Papers the AI did not score (failed batch, budget) stay unseen for the next run; scores count only for ids in their batch.
- A malformed overview entry no longer stops delivery.
- Non-Latin titles no longer collide as duplicates; one- and two-word titles (Editorial, Correction) are not used as an identity.
- arXiv papers without an HTML version fall back to the PDF.
- PubMed titles with inline markup are read in full.
- `preview` and `run --dry-run` write only the preview HTML, never the Markdown folder or the site.
- API keys stored with `paperbrief secret set` now reach LiteLLM.
- `storage.trace_keep_days: 0` keeps no AI traces.
- The GitHub Actions template saves the seen store even when Markdown delivery is off.

### Changed
- README paths are relative on GitHub and absolute on PyPI.
- The Docker image no longer includes the `pdf` extra (PyMuPDF is AGPL-licensed).
- Releases run the tests, check CHANGELOG and CITATION, and test the built wheel before any upload.
- Docs: correct example, Docker, budget, troubleshooting, privacy and security statements.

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
