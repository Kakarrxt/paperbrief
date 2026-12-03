# Security policy

## Supported versions

Security fixes go to the latest release.

## Reporting a vulnerability

Please do **not** open a public issue. Report it privately:

- Preferred: a [private security advisory on GitHub](https://github.com/Kakarrxt/paperbrief/security/advisories/new).
- Or email the maintainer: kanav@nus.edu.sg

Include the version, what you found, how to reproduce it and the impact. You will get an answer within 7 days. A fix or a plan follows as soon as possible, and you will be credited unless you prefer not to be.

## Scope notes

- PaperBrief runs on the user's own machine or CI. It reads secrets from environment variables, a local `.env` file or the OS keyring, and never writes them to config, logs or traces.
- AI traces (`paperbrief-data/logs/trace/`) contain prompts and paper text. Treat them as private.
- Prompt injection: paper titles and abstracts are untrusted text sent to an AI. Claude Code runs with tools disabled (`--tools ""`). Codex runs in a read-only sandbox in an empty temporary folder and is told not to run commands; it has no hard tool switch. Both must answer in a fixed JSON schema, so injected text can at most change a score or a summary, which the digest shows with its source link.
