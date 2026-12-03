# Stability and versions

PaperBrief follows [Semantic Versioning](https://semver.org/) from 1.0.0. This page says what a 1.x release keeps stable, and how anything that has to change is phased out.

## Stable in 1.x

| Part | Promise |
|---|---|
| `paperbrief.yaml` (`version: 1`) | Every key keeps its name and meaning. New keys may appear, always with a default that keeps the old behaviour, except where a default protects you from cost or data loss (noted in the changelog) |
| Commands and flags | Every command and flag listed in `paperbrief --help` keeps working. Output text may change; exit codes do not |
| Exit codes | `0` done (also a quiet day), `1` failed (feeds, AI or delivery), `2` AI login or key missing, `3` no network, `4` another run holds the lock |
| Run state (`paperbrief-data/state/`) | A newer 1.x opens an older state file and upgrades it in place. Going back to an older version is not supported |
| Prompts | Your overrides in `prompts/` keep working. The placeholders listed in [configuration.md](configuration.md#prompts) stay |
| Packs | A pack keeps its name. Feeds inside a pack may be added, fixed or removed when a publisher changes or closes a feed |

## Not covered

- The Python API (`import paperbrief`): the modules are internal and may change in any release.
- The HTML, Markdown and chat layout of a digest, and the wording of briefs.
- Model presets: model IDs follow what providers offer, so a preset may move to a newer model.
- AI behaviour: the same papers can get different scores on different days or models.

## Deprecation policy

1. A key, flag or command that has to change still works for at least one minor release (for example, all of 1.4.x), and prints a warning that names the replacement.
2. The changelog lists it under **Deprecated**, with the version that removes it.
3. Removal happens only in a later minor or major release, never in a patch release.

## Pre-releases

Versions such as `1.0.0rc1` are release candidates. `pip install paperbrief` skips them. To try one, name it: `pip install paperbrief==1.0.0rc1`. Avoid `pip install --pre`: it also takes pre-releases of the dependencies, which can break PaperBrief. The Docker image tag `latest` always points to a final release.

## Supported Python versions

Python 3.10 to 3.13, on Linux, macOS and Windows. A Python version is dropped only in a minor release, after its upstream end of life.
