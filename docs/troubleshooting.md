# Troubleshooting

Start with `paperbrief doctor` (add `--feeds` to test every source); it also gives advice on weak setups. Logs are in `paperbrief-data/logs/<date>.log`; the console shows a summary, `-v` shows every line. Every AI call is traced (model, time, tokens, error) in `paperbrief-data/logs/trace/<run>/`.

| Symptom | Cause | Fix |
|---|---|---|
| `No config found` | Wrong folder | `cd` to the config folder, pass `--config`, or set `PAPERBRIEF_CONFIG` |
| `Config problems … : Extra inputs are not permitted` | A typo in a key | Fix the key name (see [configuration.md](configuration.md)) |
| `models.rank.model is not set` | Preset `gemini` or `free-local` without a model | `paperbrief models gemini` or `paperbrief models ollama`, then set `model:` |
| `Claude Code is not logged in` / `Codex is not logged in` | The CLI session expired | Run `claude` or `codex login` once |
| `LiteLLM is not installed` | Missing extra | `pip install "paperbrief[api]"` |
| `AuthenticationError` | Wrong or missing API key | Check `.env`; `paperbrief secret list` shows which keys are set and where |
| `NotFound` for a model | Renamed model | Pick a current ID from the provider's docs |
| `email login failed` | Normal password, or app passwords off | Create an app password (needs 2-Step Verification) |
| Email in spam or junk | New sender | Mark it "not junk" once |
| `feed X failed: HTTPStatusError` | The site blocks scripts or moved its feed | Run `paperbrief sources check`; use `journals:` (Crossref) instead |
| `another run holds … run.lock` | Another run of this config is active | Wait for it. The lock is an OS file lock: it is released the moment that run ends, even after a crash |
| `not delivered: email: …; the next run sends it again` | A channel failed | Fix the cause (password, webhook); the next run sends the waiting digest to that channel only |
| A Claude Code or Codex setup needs an extra variable | The CLIs get a minimal environment | Name it in `PAPERBRIEF_PASS_ENV` |
| `a digest could not be sent to … for 10 days; it is saved as …` | A channel kept failing | Open the saved file; fix the channel (`paperbrief doctor`) |
| `feed X has failed N runs in a row` | A feed is down or moved | `paperbrief doctor --feeds`; disable it with `sources.disable` |
| Nothing arrives on schedule | Laptop asleep, macOS privacy block, or not installed | `paperbrief schedule status`; see [scheduling.md](scheduling.md) |
| `today (sat) is not a scheduled day` | Expected | Use `--force`, or change `schedule.days` |
| Too many papers | Floor too low or keywords too broad | `selection.min_score: 9`; add `interests.exclude` terms |
| Too few papers | Floor too high or keywords too narrow | `selection.min_score: 7`; lower `min_keyword_score`; add packs |
| Briefs say "abstract only" | Paywalled papers | Expected. Set `PAPERBRIEF_CONTACT_EMAIL` and install `[pdf]` to read open copies |
| Run is slow | Many papers at high effort | Lower `models.brief.effort`, raise `models.brief.parallel`, or set `selection.max_papers` |

Still stuck? Open an issue with the log lines. Remove any secrets and private paths first.
