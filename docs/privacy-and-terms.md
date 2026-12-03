# Privacy, data use and source terms

## What goes where

| Data | Where it goes |
|---|---|
| Your profile, keywords, paper titles, abstracts and open full text | Only to the AI provider(s) you configured. With `free-local` (Ollama), it never leaves your machine |
| API keys, passwords, webhook URLs | Your environment, `.env` or the OS keyring. Never in `paperbrief.yaml`, never in logs |
| Run state (seen papers, feed checkpoints, held papers, undelivered digests), logs, AI traces, HTML copies | `paperbrief-data/` next to your config. Traces are deleted after `trace_keep_days` |
| Digests | Only to the channels you turned on |

PaperBrief has no server, collects no telemetry and sends nothing to its authors.

**AI traces.** `paperbrief-data/logs/trace/` holds one small file per AI call: a label (for a brief, the paper's title), model, time, tokens and any error (with secrets masked; a provider's error message can quote part of the prompt). Prompts and answers are added only with `storage.trace_content: true`; then the folder holds your profile and paper text, so treat it as private and never upload it as a public artifact.

**The CLI engines.** Claude Code and Codex run as child processes with a minimal environment: system basics plus their own provider's variables. Your mail password, webhook URLs and other providers' keys are not passed to them.

## Being a good citizen

- **arXiv:** feeds come from the official RSS service. Every arXiv request is one at a time and at least 3 seconds apart, as the [arXiv API terms](https://info.arxiv.org/help/api/tou.html) ask. Thank you to arXiv for use of its open access interoperability.
- **NCBI (PubMed):** requests are spaced (3 a second at most), identify the tool as `paperbrief`, and send your contact email when set, as the [E-utilities policy](https://www.ncbi.nlm.nih.gov/books/NBK25497/) asks. Set `NCBI_API_KEY` if you run large queries.
- **Crossref, OpenAlex, bioRxiv, Unpaywall:** requests to each are spaced and one at a time per host, and a `Retry-After` answer is honoured. Set `PAPERBRIEF_CONTACT_EMAIL` so these services can contact you. It is sent as the `mailto` parameter or in the User-Agent.
- **Full text:** PaperBrief reads only text that is openly and legally available: arXiv, bioRxiv and medRxiv, open-access journal pages, and open copies found through Unpaywall. It never bypasses paywalls or logins, and it never redistributes full text: digests hold links and AI-written summaries only. On your machine, the run state keeps the abstracts of papers held for a later run (up to 14 days) and digests waiting to be sent (up to 10 days), and traces keep paper text only with `storage.trace_content`. When a brief fails, the digest shows the paper's abstract (up to 1,500 characters) instead, so a published site can contain abstracts.
- **Publisher feeds:** RSS feeds are offered for personal use. If you publish your digest as a website, it contains your own summaries and links, not publisher content.

## Accuracy

AI briefs can be wrong or miss nuance. Each brief records whether it was written from the full text or only the abstract. Check the paper before you rely on a claim, and do not use briefs for clinical decisions.

## Licences of optional parts

PaperBrief is Apache-2.0. The optional `[pdf]` extra installs PyMuPDF, which is AGPL-3.0 (or commercial). Using it on your own machine is fine; if you ship PaperBrief with `[pdf]` inside a product or a hosted service, check that the AGPL fits. The published Docker image does not include it.
