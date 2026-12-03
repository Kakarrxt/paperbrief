# Scheduling

Set `schedule:` in `paperbrief.yaml`, then:

```bash
paperbrief schedule show      # print what would be installed
paperbrief schedule install
paperbrief schedule status
paperbrief schedule remove
```

Times are this machine's local time. Each config gets its own schedule (the job name carries a short id from the config path), so two configs can run side by side.

## Missed days and catch-up

With `catch_up: true` (the default), each feed is fetched from its own last successful fetch, up to 30 days back. A feed that failed keeps its old date, so its missed days are fetched once it works again. What a feed can give back depends on its type:

| Feed type | After a missed day |
|---|---|
| bioRxiv/medRxiv, OpenAlex, Crossref, PubMed | Catch-up by date, up to the feed's `max_items` (1,000 by default; PubMed at most 9,999); a feed cut at the cap is named in the digest |
| Journal RSS | Only what the feed still lists (often the last 20 to 100 items) |
| arXiv RSS | Only today's announcements: missed days are not in the feed. Add an OpenAlex or Crossref feed if every arXiv paper matters |
| Hugging Face trending | Only today's list |

An installed schedule runs only on digest days, so a digest that failed to send (for example after a failed email) goes out at the next scheduled run. To send it sooner, run `paperbrief run`: on a day that is not scheduled, it only sends what waits in the outbox.

Papers that matched your keywords but did not fit in a run (over `interests.max_candidates`, or not scored because of a budget or an AI failure) are held and offered again for up to 14 days or 5 runs, even after the feed drops them.

## macOS (launchd)

- **Installs to:** `~/Library/LaunchAgents/com.paperbrief.run.<id>.plist`.
- **Logs:** `paperbrief-data/logs/scheduler.out` and `scheduler.err`.
- **Keep the config outside `Documents`, `Desktop` and `Downloads`.** macOS privacy protection blocks background jobs there until someone clicks Allow, and at 7 am nobody is there to click it.
- **Sleep:**
  - A Mac that is asleep runs a missed job when it wakes.
  - A closed lid on battery sleeps the Mac, even with "prevent sleep" settings.
  - To run with the lid closed, keep it on power, or use a keep-awake app such as Amphetamine, with a trigger shortly before your run time.
  - After a wake without Wi-Fi, PaperBrief waits up to `network.wait_minutes`.
- **You must be logged in.** A locked screen is fine.

## Linux (systemd or cron)

- **systemd:** `~/.config/systemd/user/paperbrief-<id>.{service,timer}`, with `Persistent=true` so missed runs catch up. To run while you are logged out: `loginctl enable-linger $USER`.
- **cron:** lines tagged `# paperbrief:<id>`, added to your crontab. Missed runs do not run late, but the next run covers the gap.

## Windows (Task Scheduler)

One weekly task per time, named `PaperBrief <id> HHMM`, running `python -m paperbrief run --config …`. In Task Scheduler, tick "Run task as soon as possible after a scheduled start is missed".

## GitHub Actions (no computer needed)

1. Create a **private** repository. Add your `paperbrief.yaml` and `profile.md`, but **not** `.env`.
2. Copy `templates/github-actions/paperbrief.yml` to `.github/workflows/paperbrief.yml`.
3. Add your secrets under Settings → Secrets and variables → Actions: for example `ANTHROPIC_API_KEY`, `PAPERBRIEF_SMTP_PASSWORD`.
4. Edit the `cron:` line. It uses **UTC**: 07:00 at UTC+8 is `0 23 * * *` on the day before.

How it behaves:
- The workflow commits the run state, `paperbrief-data/state/seen.sqlite`, back to the repository after every run, also after a failed one. It holds the papers already handled, the feed checkpoints, held papers (with their abstracts) and any digest still waiting in the outbox, so a paper is not put in a new digest twice and a failed channel is retried alone. The step reads the state and Markdown folders from your config (`paperbrief config --data-dir`). That daily commit also keeps the schedule alive: GitHub pauses scheduled workflows in repositories with no activity for 60 days.
- The CLI providers (`claude-cli`, `codex-cli`) need an interactive login, so on GitHub Actions use a `litellm` provider with an API key.
