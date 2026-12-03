# FAQ

**Is it free?**
PaperBrief is free and open source. AI costs depend on your choice:
- `free-local` (Ollama) costs nothing;
- the CLI presets use the subscription you already pay for;
- API providers bill per use.

`paperbrief cost` estimates usage, and every digest shows the actual numbers.

**Is this RAG?**
No. PaperBrief is a staged pipeline: filter, then score, then brief, then edit. "Ask your saved papers" (real retrieval-augmented generation) is on the [roadmap](roadmap.md).

**Does it read paywalled papers?**
No. It only reads open, legal full text and says "abstract only" otherwise.

**Can I use it for a whole lab?**
Yes. Write one profile for the lab and send to a shared Slack channel or a mailing list. Per-person sections are on the roadmap.

**How do I stop a paper type from showing up?**
Add words to `interests.exclude`, say so in `profile.md` ("I do not need …"), or raise `selection.min_score`.

**Can it run without my laptop?**
Yes, on GitHub Actions with an API provider; see [scheduling.md](scheduling.md).

**Why did I get nothing today?**
The log says why: today is not a scheduled day, the feeds had nothing new, no new paper matched your keywords, or none reached `selection.min_score`. If a channel failed, the next run sends the waiting digest.

**Will it send the same paper twice?**
Not in a new digest: papers are remembered by DOI, arXiv ID and title, so a preprint and its journal version with the same title count once. A digest is delivered at least once: in rare cases (a crash in the second after a mail server accepted it) the same digest can arrive twice.

**Which model is best?**
Use a cheap model for `rank` and your best affordable model for `brief`. The `edit` pass with a strong writer gives the most readable emails.
