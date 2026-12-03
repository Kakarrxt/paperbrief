# Delivery

Any number of channels can be on at once. Secrets are read from the environment or `.env` or the OS keyring, by the names given in the config.

## Email

```yaml
delivery:
  email:
    enabled: true
    smtp_preset: gmail          # gmail | outlook | custom
    sender: you.digest@gmail.com
    to: [you@work.example]
```

- **Gmail:**
  1. Turn on 2-Step Verification.
  2. Create an app password at <https://myaccount.google.com/apppasswords>.
  3. Store it: `paperbrief secret set PAPERBRIEF_SMTP_PASSWORD`, or put it in `.env`.

  If Google says app passwords are "not available", 2-Step Verification is off, or the account uses only security keys or passkeys.
- **Outlook / Microsoft 365:** many organisations turn off SMTP login for scripts. Send from a personal Gmail account to your work address instead.
- **Custom server:** set `smtp_preset: custom` with `host` and `port`. Port 465 uses SSL; any other port uses STARTTLS.
- **Resend:** set `method: resend`, give a `sender` on a verified domain, and store the key as `RESEND_API_KEY`.
- **Tip:** create a separate Gmail account used only for sending. If its app password ever leaks, nothing of value is exposed.
- **First email:** the first digest may land in spam or junk. Mark it "not junk" once.

## Slack, Discord, Telegram

```yaml
delivery:
  slack: {enabled: true, url_env: SLACK_WEBHOOK_URL}
  discord: {enabled: true, url_env: DISCORD_WEBHOOK_URL}
  telegram: {enabled: true, token_env: TELEGRAM_BOT_TOKEN, chat_id_env: TELEGRAM_CHAT_ID}
```

Chat messages carry a short version of the digest: the overview, plus a title, one line and a link for each paper. Long digests are split across several messages. Discord messages cannot ping anyone (`allowed_mentions` is empty), and Slack text is escaped, so a paper title cannot mention a channel. A missing `url_env` uses the defaults shown above.

## Markdown (and Obsidian)

```yaml
delivery:
  markdown: {enabled: true, folder: "~/Notes/PaperBrief", save_checkboxes: true}
```

Each run writes `<date> PaperBrief.md` (a second run on the same day adds ` (2)`). Each paper has a `- [ ] save — [title](link)` line. In Obsidian, a Dataview query lists everything you ticked:

````
```dataview
TASK FROM "PaperBrief" WHERE completed
```
````

## Web page and RSS

```yaml
delivery:
  site: {enabled: true, folder: site, title: "My PaperBrief", base_url: "https://you.github.io/papers", rss: true}
```

The folder gets `index.html` (the latest digest), one dated page per run (`<date> <HHMM>.html` for a second run that day), `digests.json` and `feed.xml`. Publish it with GitHub Pages or any static host.

Every run also keeps an HTML copy in `paperbrief-data/out/`; `paperbrief open` shows the newest one.

## Empty days and failures

- `send_empty: false` (the default): on days with no papers, nothing is sent.
- `notify_on_failure: true` (the default): a failed run sends a short notice to email or chat with the stage and the error.
- **Each channel is sent on its own.** One failing channel does not stop the others.
- **The outbox.** Once a digest is written, it is saved with the list of channels still to send, and its papers count as seen. A channel that fails stays in the outbox; each later run first sends what is waiting, to the channels that still need it, for up to 3 days. A channel never gets the same digest twice, and no AI work is repeated. A channel you turn off is dropped from the outbox.
