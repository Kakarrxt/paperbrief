# Privacy, data use and source terms

## What goes where

| Data | Where it goes |
|---|---|
| Your profile, keywords, paper titles, abstracts and open full text | Only to the AI provider(s) you configured. With `free-local` (Ollama), it never leaves your machine |
| API keys, passwords, webhook URLs | Your environment, `.env` or the OS keyring. Never in `paperbrief.yaml`, never in logs |
| Seen-paper history, logs, AI traces, previews | `paperbrief-data/` next to your config. Traces are deleted after `trace_keep_days` |
| Digests | Only to the channels you turned on |

PaperBrief has no server, collects no telemetry and sends nothing to its authors.

**AI traces.** `paperbrief-data/logs/trace/` contains full prompts, including your profile and the paper text. Treat that folder as private. On GitHub Actions, do not upload it as a public artifact.

## Being a good citizen

- **arXiv:** feeds come from the official RSS service. Every arXiv request is one at a time and at least 3 seconds apart, as the [arXiv API terms](https://info.arxiv.org/help/api/tou.html) ask. Thank you to arXiv for use of its open access interoperability.
- **NCBI (PubMed):** requests are spaced. Set `NCBI_API_KEY` if you run large queries.
- **Crossref, OpenAlex, Unpaywall:** set `PAPERBRIEF_CONTACT_EMAIL` so these services can contact you. It is sent as the `mailto` parameter or in the User-Agent.
- **Full text:** PaperBrief reads only text that is openly and legally available: arXiv, bioRxiv and medRxiv, open-access journal pages, and open copies found through Unpaywall. It never bypasses paywalls or logins, and it never redistributes full text: digests hold links and AI-written summaries only. On your own machine, the AI traces (`paperbrief-data/logs/trace/`) keep each prompt, including the paper text sent to the AI, for `storage.trace_keep_days` (default 14). Set it to 0 to keep no traces at all.
- **Publisher feeds:** RSS feeds are offered for personal use. If you publish your digest as a website, it contains your own summaries and links, not publisher content.

## Accuracy

AI briefs can be wrong or miss nuance. Each brief records whether it was written from the full text or only the abstract. Check the paper before you rely on a claim, and do not use briefs for clinical decisions.
