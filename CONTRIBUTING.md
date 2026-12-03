# Contributing to PaperBrief

Thanks for helping. Bug reports, new source packs, AI providers, delivery channels, docs and fixes are all welcome.

## Ground rules

- Be kind; see the [Code of Conduct](CODE_OF_CONDUCT.md).
- Open an issue before a large change, so we can agree on the approach.
- Never commit secrets, personal data or real digests. The tests include a leak check.
- Keep sources legal and polite. Use official feeds and APIs, respect rate limits, and never bypass a paywall.

## Your first contribution

1. Pick an issue labelled [`good first issue`](https://github.com/Kakarrxt/paperbrief/labels/good%20first%20issue), or suggest a new source pack with the **New source pack** issue form.
2. Say in the issue that you are working on it.
3. Follow the setup below, make the change with a test, and open a pull request. The template lists what to check.

A new pack is a good start: one YAML file, no Python, and `paperbrief sources check --pack <name>` tells you if it works.

## Development setup

```bash
git clone https://github.com/Kakarrxt/paperbrief && cd paperbrief
python -m venv .venv && source .venv/bin/activate     # or: uv venv && source .venv/bin/activate
pip install -e ".[all,dev]"
pre-commit install                                     # optional: lint and secret scan on commit
make test                                              # offline tests, no network, no AI
```

| Command | What it does |
|---|---|
| `make test` | Unit and integration tests, fully offline (fixtures + mock AI); CI also runs them on Windows |
| `make lint` | ruff and mypy |
| `make format` | ruff format |
| `make live` | Live tests: real feeds, and one tiny call to each logged-in AI CLI (`PAPERBRIEF_LIVE=1`) |
| `make feeds` | Fetch every pack feed once |
| `make build` | Build the wheel and sdist |

## How to add…

**A source pack:**
1. Add `src/paperbrief/packs/<name>.yaml` with a `description` and `feeds` (see the existing packs).
2. Run `paperbrief sources check --pack <name>`.
3. Prefer official RSS feeds or Crossref (by ISSN or DOI prefix).
4. Set `filter: true` on high-volume feeds.

**A feed type:**
1. Write a fetcher in `sources/feeds.py` or `sources/apis.py` that returns `list[Paper]`.
2. Register it in `sources/__init__.py:FETCHERS` and add the type to `config/schema.py:Feed`.
3. Add a fixture and a test in `tests/unit/test_sources.py`.

**An AI provider:**
1. Add an engine to `llm/engines.py` with the signature `(stage, system, prompt, schema) -> (dict, tokens, cost)`.
2. Raise `AuthError` for login or key problems and `ModelNotFound` for bad model IDs.
3. Register it in `llm/core.py:_engine` and in `config/schema.py:Provider`.
4. Add a test with a faked subprocess or client.

**A delivery channel:**
1. Add it to `deliver/__init__.py` and a config block to `config/schema.py:Delivery`.
2. Read secrets only through `secrets.get(NAME)`.
3. Document it in `docs/delivery.md`.

**Prompt changes:** edit `src/paperbrief/prompts/*.md`. Say in the pull request what you changed and why, with a before-and-after example digest (no private content).

## Code style

- Python 3.10+, ruff (line length 120), type hints on public functions.
- Comments only where the logic is not obvious.
- A new behaviour comes with a test. Tests must run offline: use `tests/conftest.py` fixtures and the `mock` provider.

## Pull requests

1. Branch from `main`.
2. Keep each pull request focused.
3. Update `CHANGELOG.md` under "Unreleased".
4. `make lint test` passes. CI runs on Python 3.10–3.13 on Linux and macOS.
5. Describe what changed and how you tested it.

By contributing, you agree that your contribution is licensed under Apache-2.0.
