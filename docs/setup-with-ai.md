# Setting up with an AI assistant

There are two ways to let an AI do the setup. Both leave you with plain files that you can still edit by hand.

## 1. Built in: `paperbrief init --ai`

```bash
paperbrief init --preset claude-cli --ai "I am a hydrologist; I model floods with satellite data and want ML methods I could borrow" \
                --seeds 10.1038/s41561-024-01234-5 2405.01234
```

The `brief` model of the chosen preset:
- reads your description and the abstracts of the seed papers;
- writes `profile.md`, the `interests.keywords`, followed `authors` and a pack choice into `paperbrief.yaml`.

Review both files before your first run.

## 2. Any assistant (Claude Code, Codex, ChatGPT, …)

Give your assistant this page plus your `paperbrief.yaml`, and ask it to set things up. Rules for the assistant:

1. Edit only `paperbrief.yaml`, `profile.md` and files in `prompts/`. Never write secrets into them. Secrets go in `.env` or `paperbrief secret set NAME`.
2. Keep every key valid according to [configuration.md](configuration.md). Unknown keys are errors.
3. `profile.md`: 150–300 plain words.
   - What the user works on, their methods and questions.
   - What they want to learn from other fields.
   - What they do **not** need.
4. `interests.keywords`: 3–8 topic groups, each with 5–20 terms exactly as they appear in titles and abstracts. Short all-caps terms match case exactly.
5. `sources.packs`: choose from `paperbrief packs`; add specific journals under `sources.journals`.
6. `models`: pick a preset that matches what the user has (CLI logins or API keys); check model IDs with `paperbrief models <provider>`.
7. After editing, run `paperbrief doctor`, then `paperbrief preview`, and show the user the result.
8. To tune: raise `selection.min_score` if there are too many papers; lower it, or widen the keywords, if there are too few.
