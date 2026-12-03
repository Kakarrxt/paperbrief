# Security policy

## Supported versions

Security fixes go to the latest release.

## Reporting a vulnerability

Please do **not** open a public issue. Report it privately:

- Preferred: a [private security advisory on GitHub](https://github.com/Kakarrxt/paperbrief/security/advisories/new).
- Or email the maintainer: kanav@nus.edu.sg

Include the version, what you found, how to reproduce it and the impact. You will get an answer within 7 days. A fix or a plan follows as soon as possible, and you will be credited unless you prefer not to be.

## Scope notes

- PaperBrief runs on the user's own machine or CI. It reads secrets from environment variables, a local `.env` file or the OS keyring. It never writes them to config, and it masks every secret value it has read in logs, traces, failure notices and command output.
- AI traces (`paperbrief-data/logs/trace/`) hold call metadata. With `storage.trace_content: true` they also hold prompts and paper text; treat them as private then.
- The run state (`paperbrief-data*/state/seen.sqlite`) holds abstracts of held papers and digests waiting to be sent. The GitHub Actions template commits it, so keep that repository private.
- URLs found in feed or paper text (landing pages, open PDFs) are fetched only when they resolve to public addresses, at every redirect; a host that does not resolve is refused. The check and the connection look up the name separately, so a domain whose DNS answer changes in between (DNS rebinding) is not caught. Feeds you configure yourself are not restricted.
- Known limits: a run of PaperBrief 0.1.x still in progress during an upgrade does not take the new OS lock; let it finish first.
- Prompt injection: paper titles, abstracts and full text are untrusted text sent to an AI.
  - Claude Code runs with tools turned off (`--tools ""`, `--strict-mcp-config`).
  - Codex runs in its read-only sandbox in an empty temporary folder and is told not to run commands or read files, but it has no switch that turns tools off. A crafted paper could make it read files the user can read, and put what it read into a brief. For feeds you do not trust, prefer `claude-cli` or an API provider.
  - Every engine must answer in a fixed JSON schema, and the digest shows each brief with its source link.
- The Claude Code and Codex CLIs get a minimal environment. Claude Code also gets `AWS_*` and `GOOGLE_*` variables, because its Bedrock and Vertex logins use them; both get proxy and certificate variables, so they work behind a company proxy.
