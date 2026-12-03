"""Command line: paperbrief <command>. Run `paperbrief --help` for the list."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, FileSystemLoader

from paperbrief import __version__, net
from paperbrief import schedule as sched
from paperbrief.config import loader
from paperbrief.config.loader import ConfigError, Settings
from paperbrief.llm.core import AuthError, Ledger, ask
from paperbrief.llm.presets import PRESET_NOTES, PRESETS, SET_ME
from paperbrief.secrets import scrub

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
CHECK_DAYS = 30


def _settings(args) -> Settings:
    st = loader.load(getattr(args, "config", None))
    net.set_contact_env(st.config.network.contact_email_env)
    for w in st.warnings:
        print(f"warning: {w}", file=sys.stderr)
    return st


# ---------------------------------------------------------------- init


def _input(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        raise SystemExit(
            "\nNo answer: input is closed (a script, pipe or CI). "
            "Run `paperbrief init --non-interactive` with --preset and --packs instead."
        ) from None


def _ask(question: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    answer = _input(f"{question}{hint}: ").strip()
    return answer or default


def _choose(question: str, options: list[str], default: str) -> str:
    print(question)
    for i, o in enumerate(options, 1):
        print(f"  {i}. {o}{'  (default)' if o == default else ''}")
    raw = _input("> ").strip()
    if raw.isdigit() and 1 <= int(raw) <= len(options):
        return options[int(raw) - 1]
    return raw if raw in options else default


def _write_config(target: Path, values: dict, profile: str, force: bool) -> None:
    cfg_path = target / "paperbrief.yaml"
    if cfg_path.exists() and not force:
        raise SystemExit(f"{cfg_path} exists. Use --force to overwrite, or edit it by hand.")
    target.mkdir(parents=True, exist_ok=True)
    env = Environment(loader=FileSystemLoader(Path(loader.__file__).parent), trim_blocks=True, lstrip_blocks=True)
    cfg_path.write_text(env.get_template("template.yaml.j2").render(**values), encoding="utf-8")
    if not (target / "profile.md").exists() or force:
        (target / "profile.md").write_text(profile.strip() + "\n", encoding="utf-8")
    env_file = target / ".env"
    if not env_file.exists():
        example = Path(__file__).resolve().parent / "data" / "env.example"
        env_file.write_text(
            example.read_text(encoding="utf-8")
            if example.exists()
            else "# Put secrets here (never commit this file)\n",
            encoding="utf-8",
        )
        env_file.chmod(0o600)
    gi = target / ".gitignore"
    have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    missing = [rule for rule in (".env", "paperbrief-data*/") if rule not in have]
    if missing:
        # Also in an existing repository: .env holds secrets and must never be committed.
        lead = "\n" if have and have[-1].strip() else ""
        with gi.open("a", encoding="utf-8") as f:
            f.write(lead + "\n".join(missing) + "\n")
    print(f"\nWrote {cfg_path}, profile.md, .env and .gitignore in {target}")


# A preset is "ready" when what it needs is on this machine: a CLI on PATH, or LiteLLM plus a key (or Ollama).
PRESET_NEEDS: dict[str, list[tuple[str, str]]] = {
    "subscription-cli": [("bin", "claude"), ("bin", "codex")],
    "claude-cli": [("bin", "claude")],
    "codex-cli": [("bin", "codex")],
    "anthropic": [("mod", "litellm"), ("key", "ANTHROPIC_API_KEY")],
    "openai": [("mod", "litellm"), ("key", "OPENAI_API_KEY")],
    "gemini": [("mod", "litellm"), ("key", "GEMINI_API_KEY")],
    "free-local": [("mod", "litellm"), ("bin", "ollama")],
}


def missing_for(preset: str) -> list[str]:
    import importlib.util

    from paperbrief import secrets

    missing = []
    for kind, name in PRESET_NEEDS.get(preset, []):
        if kind == "bin" and not (shutil.which(name) or os.environ.get(f"PAPERBRIEF_{name.upper()}_BIN")):
            missing.append(f"the `{name}` command")
        elif kind == "mod" and importlib.util.find_spec(name) is None:
            missing.append("pip install 'paperbrief[api]'")
        elif kind == "key" and not secrets.get(name):
            missing.append(name)
    return missing


def ready_presets() -> list[str]:
    return [p for p in PRESET_NEEDS if not missing_for(p)]


def cmd_init(args) -> int:
    packs = loader.list_packs()
    target = Path(args.dir).expanduser().resolve()
    values: dict[str, Any] = {
        "reader_level": "researcher",
        "language": "English",
        "keywords": {},
        "authors": [],
        "packs": [],
        "preset": args.preset or (ready_presets() or ["claude-cli"])[0],
        "stage_overrides": "",
        "days": DAYS[:5],
        "times": ["07:00"],
        "frequency": "daily",
        "email_enabled": "false",
        "smtp_preset": "gmail",
        "sender": "",
        "to": [],
    }
    profile = "Describe your research here in plain words: topics, methods, questions, and what you do not need.\n"
    if args.packs:
        values["packs"] = [p.strip() for p in args.packs.split(",") if p.strip()]
        unknown = [p for p in values["packs"] if p not in packs]
        if unknown:
            raise SystemExit(f"Unknown pack(s): {', '.join(unknown)}. Available: {', '.join(packs)}")
    if not args.non_interactive:
        print(
            "PaperBrief setup. Press Enter to accept a default. You can change everything later in paperbrief.yaml.\n"
        )
        print("Source packs:")
        for name, pack in packs.items():
            print(f"  {name:16} {pack.get('description', '')}")
        chosen = _ask("Packs to use (comma-separated)", ",".join(values["packs"]) or "ml")
        named = [p.strip() for p in chosen.split(",") if p.strip()]
        for p in named:
            if p not in packs:
                print(f"  skipped unknown pack '{p}'")
        values["packs"] = [p for p in named if p in packs]
        ready = ready_presets()
        print("\nModel presets (ready = works on this computer now):")
        for name, note in PRESET_NOTES.items():
            if name == "mock":
                continue
            need = missing_for(name)
            print(f"  {name:17} {'ready  ' if not need else 'needs ' + ', '.join(need) + '; '}{note}")
        if not ready:
            print("  None is ready yet. Install Claude Code or Codex, or add an API key; you can change it later.")
        values["preset"] = _choose("Preset?", [p for p in PRESETS if p != "mock"], values["preset"])
        if values["preset"] in ("gemini", "free-local") and not args.model:
            args.model = _ask("Model ID for every stage (see `paperbrief models`)", "") or None
        values["reader_level"] = _choose(
            "Reader level?", ["student", "researcher", "clinician", "general"], "researcher"
        )
        values["language"] = _ask("Language of the briefs", "English")
        desc = _ask("Describe your research in one or two sentences (used for your profile)", "")
        if desc:
            profile = desc
        days = _ask("Days to run (daily, weekdays, or e.g. mon,wed,fri)", "weekdays")
        values["days"] = (
            DAYS
            if days == "daily"
            else DAYS[:5]
            if days == "weekdays"
            else [d for d in days.split(",") if d in DAYS] or DAYS[:5]
        )
        values["times"] = [_ask("Time (HH:MM, 24-hour, this computer's time)", "07:00")]
        if _ask("Send by email? (y/n)", "n").lower().startswith("y"):
            values["email_enabled"] = "true"
            values["smtp_preset"] = _choose("Email provider?", ["gmail", "outlook", "custom"], "gmail")
            values["sender"] = _ask("Sender address (the account that sends)", "")
            values["to"] = [
                a.strip() for a in _ask("Send to (comma-separated)", values["sender"]).split(",") if a.strip()
            ]
            if _ask("Store the email app password in the OS keyring now? (y/n)", "y").lower().startswith("y"):
                from paperbrief import secrets

                pw = getpass.getpass("App password (input hidden): ")
                if pw and not secrets.put("PAPERBRIEF_SMTP_PASSWORD", pw):
                    print("Keyring not available (pip install 'paperbrief[keyring]'); put it in .env instead.")
    if args.model:
        values["model"] = _full_model(values["preset"], args.model)
        values["stage_overrides"] = "\n".join(
            f'  {s}: {{model: "{values["model"]}"}}' for s in _model_stages(values["preset"])
        )
    elif not args.non_interactive or args.preset is None:
        need = missing_for(values["preset"])
        if need:
            print(f"note: preset {values['preset']} needs {', '.join(need)} before it can run.")
    if args.ai:
        values, profile = _ai_profile(args, values, profile, packs)
    _write_config(target, values, profile, args.force)
    print(
        "\nNext steps:\n  1. Edit profile.md (who you are, what you need).\n  2. paperbrief doctor\n"
        "  3. paperbrief preview\n  4. paperbrief schedule install"
    )
    return 0


def _full_model(preset: str, model: str) -> str:
    prefix = {"gemini": "gemini/", "free-local": "ollama/"}.get(preset, "")
    return model if (not prefix or model.startswith(prefix)) else prefix + model


def _model_stages(preset: str) -> list[str]:
    return [
        name for name, v in PRESETS.get(preset, {}).items() if v.get("enabled", True) and v.get("provider") != "none"
    ]


def _ai_profile(args, values: dict, profile: str, packs: dict) -> tuple[dict, str]:
    from paperbrief.config.schema import Config, Models, Stage
    from paperbrief.pipeline.ai import draft_profile
    from paperbrief.sources.resolve import resolve

    model = values.get("model")
    own = {s: Stage(model=model) for s in _model_stages(values["preset"])} if model else {}
    try:
        cfg = Config(models=Models(preset=values["preset"], **own))
        stages = loader._stages(cfg)
    except ConfigError as exc:
        raise SystemExit(f"{exc}\nGive the model with --model.") from None
    if any(loader.SET_ME in st.model for st in stages.values() if st.enabled):
        raise SystemExit(f"Preset {values['preset']} needs a model: add --model (see `paperbrief models`).")
    st = Settings(cfg, Path(args.dir).resolve() / "paperbrief.yaml", Path(args.dir).resolve(), "", stages, [])
    seeds = []
    with net.client() as http:
        for ident in args.seeds or []:
            try:
                seeds.append(resolve(ident, http))
            except Exception as exc:
                print(f"could not look up {ident}: {scrub(str(exc))}")
    print(f"Asking the AI to draft your profile from your description and {len(seeds)} papers...")
    draft = draft_profile(st, Ledger(), args.ai, seeds, list(packs))
    values["keywords"] = {k["name"].replace(" ", "_").lower(): k["terms"] for k in draft.get("keywords", [])}
    values["authors"] = draft.get("authors", [])
    values["packs"] = sorted(set(values["packs"]) | set(draft.get("packs", [])))
    return values, draft.get("description", profile)


# ---------------------------------------------------------------- checks


PLACEHOLDER_PROFILE = "Describe your research here"
FILTERED_BY_DEFAULT = {
    "arxiv",
    "rxiv",
    "openalex",
    "pubmed",
}  # high-volume types: keyword filter on unless filter: false


def advice(st: Settings) -> list[str]:
    """Setup problems that do not stop a run but make it poor or costly."""
    from paperbrief import secrets
    from paperbrief.llm.engines import API_KEY_ENV

    out = []
    if not st.feeds:
        out.append("no sources: add sources.packs (see `paperbrief packs`) or sources.feeds")
    if not st.profile_text.strip() or PLACEHOLDER_PROFILE in st.profile_text:
        out.append("profile.md still has the example text: describe your work so briefs can say why a paper matters")
    it = st.config.interests
    filtered = [f.name for f in st.feeds if (f.filter if f.filter is not None else f.type in FILTERED_BY_DEFAULT)]
    if filtered and not it.authors and not any(t.terms for t in it.keywords.values()):
        out.append(
            f"no keywords or authors: {len(filtered)} keyword-filtered feeds (e.g. {filtered[0]}) send every paper "
            f"to the AI scorer, up to interests.max_candidates ({it.max_candidates}) per run"
        )
    for name, stg in st.stages.items():
        if stg.enabled and stg.provider == "litellm":
            env = next((e for prefix, e in API_KEY_ENV.items() if stg.model.startswith(prefix)), "")
            if env and not secrets.get(env):
                out.append(f"models.{name} uses {stg.model} but {env} is not set (.env or `paperbrief secret set`)")
    return out


def cmd_doctor(args) -> int:
    from paperbrief import secrets
    from paperbrief.sources import fetch_one

    ok = True
    try:
        st = _settings(args)
    except ConfigError as e:
        print(f"config: FAIL\n{e}")
        return 1
    print(f"config: ok ({st.path})\n  data dir: {st.data_dir}\n  sources: {len(st.feeds)} feeds")
    if not st.feeds:
        print("  sources: FAIL (no packs, journals or feeds; add some to the config)")
        ok = False
    for name, s in st.stages.items():
        print(
            f"  {name:9} {s.provider:11} {s.model} (effort {s.effort})"
            if s.enabled and s.provider != "none"
            else f"  {name:9} off"
        )
    d = st.config.delivery
    needed = []
    if d.email.enabled:
        needed.append(d.email.resend_key_env if d.email.method == "resend" else d.email.password_env)
    needed += [w.url_env for w in (d.slack, d.discord) if w.enabled]
    if d.telegram.enabled:
        needed += [d.telegram.token_env, d.telegram.chat_id_env]
    for n in needed:
        found = bool(secrets.get(n))
        ok &= found
        print(f"secret {n}: {'ok' if found else 'MISSING (add it to .env or `paperbrief secret set ' + n + '`)'}")
    if not args.no_ai:
        tried = set()
        for s in st.stages.values():
            if not s.enabled or s.provider == "none" or (s.provider, s.model) in tried:
                continue
            tried.add((s.provider, s.model))
            try:
                ask(
                    s.model_copy(update={"timeout": 180}),
                    Ledger(),
                    "Reply with JSON.",
                    'Return {"ok": "yes"}',
                    {"type": "object", "properties": {"ok": {"type": "string"}}, "required": ["ok"]},
                    "doctor",
                )
                print(f"ai {s.provider}/{s.model}: ok")
            except Exception as exc:
                ok = False
                print(f"ai {s.provider}/{s.model}: FAIL ({scrub(str(exc))})")
    if args.feeds:
        with net.client(30) as http:
            for f in st.feeds:
                try:
                    count = len(fetch_one(f, http, date.today() - timedelta(days=CHECK_DAYS)))
                    print(f"feed {f.name}: ok ({count} items)")
                except Exception as exc:
                    ok = False
                    print(f"feed {f.name}: FAIL ({type(exc).__name__}: {scrub(str(exc))})")
    for w in sched.warnings(st):
        print(f"note: {w}")
    for a in advice(st):
        print(f"advice: {a}")
    print("\nAll checks passed." if ok else "\nSome checks failed (see above).")
    return 0 if ok else 1


def cmd_sources(args) -> int:
    from paperbrief.sources import fetch_one

    packs = loader.list_packs()
    names = [args.pack] if args.pack else list(packs)
    bad = 0
    with net.client(30) as http:
        for name in names:
            print(f"[{name}] {packs[name].get('description', '')}")
            for raw in packs[name].get("feeds", []):
                from paperbrief.config.schema import Feed

                f = Feed(**raw)
                if args.action == "list":
                    print(f"  {f.type:11} {f.name}")
                    continue
                try:
                    n = len(fetch_one(f, http, date.today() - timedelta(days=CHECK_DAYS)))
                    print(f"  ok   {n:4d}  {f.name}")
                except Exception as exc:
                    bad += 1
                    print(f"  FAIL       {f.name}: {type(exc).__name__}: {scrub(str(exc))[:120]}")
    if args.action == "check":
        print(f"\n{bad} failing feed(s). Counts cover the last {CHECK_DAYS} days; RSS feeds list what they show now.")
    return 1 if bad else 0


def cmd_packs(args) -> int:
    for name, pack in loader.list_packs().items():
        print(f"{name:16} {len(pack.get('feeds', [])):3d} feeds  {pack.get('description', '')}")
    return 0


def cmd_models(args) -> int:
    if not args.provider:
        for name, stages in PRESETS.items():
            print(f"{name}: {PRESET_NOTES.get(name, '')}")
            for s, v in stages.items():
                print(f"    {s:9} {v.get('provider')} {v.get('model')} effort={v.get('effort', '-')}")
        print(
            "\nList models for one provider: paperbrief models <openai|anthropic|gemini|ollama|openrouter|claude-cli|codex-cli>"
        )
        return 0
    if args.provider == "ollama":
        if not shutil.which("ollama"):
            print("Ollama is not installed: https://ollama.com/download")
            return 1
        print(subprocess.run(["ollama", "list"], capture_output=True, text=True).stdout)
        print("Use as model: ollama/<name>, e.g. ollama/<name from the list>")
        return 0
    if args.provider in ("claude-cli", "codex-cli"):
        tool = "Claude Code" if args.provider == "claude-cli" else "Codex"
        used = sorted(
            {v["model"] for st in PRESETS.values() for v in st.values() if v.get("provider") == args.provider}
        )
        print(f"{args.provider} passes the model name to the {tool} CLI. Models the presets use:")
        for m in used:
            print(f"  {m}")
        print(f"Any model your {tool} login offers works. `paperbrief doctor` makes a test call for each.")
        return 0
    try:
        import litellm
    except ImportError:
        print("Install API support first: pip install 'paperbrief[api]'")
        return 1
    names = sorted(
        k
        for k, v in litellm.model_cost.items()
        if v.get("litellm_provider", "").startswith(args.provider) and v.get("mode") == "chat"
    )
    for n in names:
        print(n if "/" in n else f"{args.provider}/{n}")
    print(
        f"\n{len(names)} chat models known to LiteLLM {getattr(litellm, '__version__', '')}. Check the provider's docs for the newest IDs."
    )
    return 0


def cmd_cost(args) -> int:
    st = _settings(args)
    it, sel = st.config.interests, st.config.selection
    candidates = it.max_candidates
    selected = sel.max_papers or max(5, candidates // 12)
    rows = []
    for name, s in st.stages.items():
        if not s.enabled or s.provider == "none":
            continue
        calls = {
            "rank": -(-candidates // s.batch_size),
            "brief": selected,
            "edit": -(-selected // s.batch_size),
            "overview": 1,
        }[name]
        per = {
            "rank": 25_000,
            "brief": 15_000 if st.config.brief.full_text else 3_000,
            "edit": 12_000,
            "overview": 3_000,
        }[name]
        rows.append((name, s.provider, s.model, calls, calls * per))
    print(f"Rough estimate for one run (up to {candidates} candidates, about {selected} selected):")
    for r in rows:
        print(f"  {r[0]:9} {r[1]:11} {r[2]:32} ~{r[3]:4d} calls  ~{r[4]:,} tokens")
    print(f"  total ~{sum(r[4] for r in rows):,} tokens. Real numbers appear in every digest footer and log.")
    return 0


# ---------------------------------------------------------------- runs


def cmd_run(args, dry_run: bool = False) -> int:
    from paperbrief.pipeline import run as runner

    st = _settings(args)
    runner.setup_logging(st, args.verbose)
    since = date.fromisoformat(args.since) if getattr(args, "since", None) else None
    return runner.run(st, dry_run=dry_run or args.dry_run, force=args.force or dry_run, since=since)


def cmd_preview(args) -> int:
    from paperbrief.pipeline import run as runner

    args.dry_run, args.force = True, True
    code = cmd_run(args, dry_run=True)
    if code == 0:
        if runner.last_html:
            print(f"\nPreview written (nothing sent): {runner.last_html}")
        else:
            print("\nNo preview today: no paper was selected (nothing new, or nothing reached selection.min_score).")
    return code


def cmd_add(args) -> int:
    from paperbrief import deliver, render
    from paperbrief.pipeline import ai
    from paperbrief.pipeline import run as runner
    from paperbrief.sources.resolve import resolve
    from paperbrief.store import RunLock

    st = _settings(args)
    runner.setup_logging(st, args.verbose)
    ids = list(args.ids)
    if args.file:
        ids += [
            ln.split("#", 1)[0].strip()
            for ln in Path(args.file).read_text(encoding="utf-8").splitlines()
            if ln.split("#", 1)[0].strip()
        ]
    if not ids:
        print("Give at least one DOI, arXiv ID or title:<words>, or --file.")
        return 1
    papers, failed = [], []
    with net.client() as http:
        for i in ids:
            try:
                papers.append(resolve(i, http))
            except Exception as exc:
                failed.append(i)
                print(f"could not look up {i}: {scrub(str(exc))}")
    if not papers:
        return 1
    ledger = runner.ledger_for(st)
    try:
        try:
            ranked = ai.rank(papers, st, ledger, floor=0)
        except AuthError:
            raise
        except RuntimeError as exc:
            print(scrub(str(exc)))
            ranked = []
        glance, notes = runner.analyse(st, ledger, ranked) if ranked else ({}, [])
    except AuthError as exc:
        print(scrub(str(exc)))
        return 2
    if not ranked:
        print("No paper could be scored (the AI answer was not usable); nothing was sent. Try again later.")
        return 1
    ctx = render.context(
        ranked,
        "PaperBrief (added papers)",
        {"fetched": len(ids), "candidates": len(papers), "selected": len(ranked)},
        [f"not found: {f}" for f in failed] + notes + ([f"AI usage: {ledger.line()}"] if ledger.line() else []),
        st.config.selection.top_picks,
        glance,
    )
    ctx["added"] = True
    if args.dry_run:
        done, errs = deliver.write_local(st, ctx, dry_run=True), list[str]()
    else:
        try:
            # The lock keeps a scheduled run and `add` from sending or marking at the same time.
            with RunLock(st.dir("state") / "run.lock"):
                done, errs = deliver.publish(st, runner.open_store(st), ctx, ranked)
        except RuntimeError as exc:
            if "another run holds" not in str(exc):
                raise
            print("A scheduled run is active; try again when it ends.")
            return 4
    print("delivered:", ", ".join(done))
    if errs:
        print("not delivered: " + "; ".join(errs) + " (the next scheduled run sends it again)")
    return 1 if errs else 0


def cmd_schedule(args) -> int:
    st = _settings(args)
    if args.action == "show":
        b = sched.backend(st)
        if b == "launchd":
            print(sched.launchd_plist(st).decode())
        elif b == "systemd":
            print("\n\n".join(sched.systemd_units(st)))
        elif b == "cron":
            print("\n".join(sched.cron_lines(st)))
        elif b == "windows":
            print("\n".join(" ".join(c) for c in sched.windows_commands(st)))
        else:
            print(sched.install(st))
        return 0
    print({"install": sched.install, "remove": sched.remove, "status": sched.status}[args.action](st))
    if args.action == "install":
        for w in sched.warnings(st):
            print(f"note: {w}")
    return 0


def _secret_names(args) -> list[str]:
    """The secrets the config (if one is found) needs, plus the API keys its LiteLLM models read."""
    from paperbrief.llm.engines import API_KEY_ENV

    try:
        st = loader.load(getattr(args, "config", None))
    except ConfigError:
        return ["PAPERBRIEF_SMTP_PASSWORD", *API_KEY_ENV.values()]
    d = st.config.delivery
    names = []
    if d.email.enabled:
        names.append(d.email.resend_key_env if d.email.method == "resend" else d.email.password_env)
    names += [w.url_env for w in (d.slack, d.discord) if w.enabled]
    if d.telegram.enabled:
        names += [d.telegram.token_env, d.telegram.chat_id_env]
    for stg in st.stages.values():
        if stg.enabled and stg.provider == "litellm":
            for model in [stg.model, *stg.fallback]:
                names += [e for prefix, e in API_KEY_ENV.items() if model.startswith(prefix)]
    return list(dict.fromkeys(n for n in names if n))


def cmd_secret(args) -> int:
    from paperbrief import secrets

    if args.action == "list":
        names = _secret_names(args)
        for name in names:
            found = secrets.where(name)
            print(f"{name:28} {'set (' + found + ')' if found else 'not set'}")
        if not names:
            print("This config needs no secrets: no email, chat or API-key model is turned on.")
        print("\nOnly names are shown, never values. 'environment' includes the .env file next to the config.")
        return 0
    if not args.name:
        print(f"secret {args.action} needs a NAME, e.g. PAPERBRIEF_SMTP_PASSWORD")
        return 1
    if args.action == "set":
        value = getpass.getpass(f"Value for {args.name} (input hidden): ")
        if secrets.put(args.name, value):
            print(f"Stored {args.name} in the OS keyring.")
            return 0
        print("Keyring not available. Install it (pip install 'paperbrief[keyring]') or put the value in .env.")
        return 1
    if args.action == "delete":
        if secrets.delete(args.name):
            print(f"Deleted {args.name} from the OS keyring.")
            return 0
        print(f"{args.name} is not in the OS keyring (a value in .env or the environment is not touched).")
        return 1
    found = secrets.where(args.name)
    print(f"{args.name}: {'set (' + found + ')' if found else 'not set'}")
    return 0


def cmd_demo(args) -> int:
    """A sample digest from bundled data: no network, no AI account, nothing sent."""
    import tempfile

    from paperbrief import render
    from paperbrief.models import Paper

    data = json.loads((Path(__file__).resolve().parent / "data" / "sample_digest.json").read_text(encoding="utf-8"))
    papers = [Paper(**p) for p in data["papers"]]
    glance = {
        "themes": data["glance"]["themes"],
        "start_with": [(papers[i], why) for i, why in data["glance"]["start_with"]],
    }
    ctx = render.context(
        papers,
        "PaperBrief demo",
        data["stats"],
        data["notes"],
        data.get("top_picks", 3),
        glance,
        day=date.fromisoformat(data["day"]),
    )
    folder = Path(args.dir).expanduser() if args.dir else Path(tempfile.mkdtemp(prefix="paperbrief-demo-"))
    folder.mkdir(parents=True, exist_ok=True)
    page = folder / "paperbrief-demo.html"
    page.write_text(render.email_html(ctx), encoding="utf-8")
    print(f"Sample digest written: {page}")
    print(f"It shows {len(papers)} real arXiv papers from {data['day']}, briefed by {data['made_with']}.")
    print("Make your own: paperbrief init, then paperbrief preview.")
    if args.open:
        _open(page)
    return 0


def _open(path: Path) -> None:
    import webbrowser

    webbrowser.open(path.resolve().as_uri())


def cmd_open(args) -> int:
    st = _settings(args)
    pages = sorted(st.dir("out").glob("*.html"), key=lambda p: p.stat().st_mtime)
    if not pages:
        print("No digest yet. Run `paperbrief preview` first.")
        return 1
    print(pages[-1])
    if not args.print_only:
        _open(pages[-1])
    return 0


def cmd_config(args) -> int:
    st = _settings(args)
    if args.data_dir:
        print(st.data_dir)
        return 0
    if args.markdown_dir:
        print(st.out_path(st.config.delivery.markdown.folder) if st.config.delivery.markdown.enabled else "")
        return 0
    data = st.config.model_dump(exclude_defaults=False)
    data["models"] = {k: v.model_dump() for k, v in st.stages.items()}
    print(yaml.safe_dump(json.loads(json.dumps(data)), sort_keys=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="paperbrief", description="Daily AI briefs of new research papers, for any field."
    )
    ap.add_argument("--version", action="version", version=f"paperbrief {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def with_config(p):
        p.add_argument("--config", help="path to paperbrief.yaml (default: ./paperbrief.yaml or ~/.config/paperbrief/)")
        return p

    p = sub.add_parser("init", help="create paperbrief.yaml (interactive, or --non-interactive)")
    p.add_argument("--dir", default=".", help="folder to write the config into (default: current folder)")
    p.add_argument("--preset", choices=list(PRESETS), help="model preset")
    p.add_argument("--packs", help="comma-separated source packs, e.g. biomed,ml")
    p.add_argument(
        "--ai", metavar="DESCRIPTION", help="let the AI draft your profile, keywords and packs from this description"
    )
    p.add_argument("--seeds", nargs="*", help="DOIs or arXiv IDs of papers you like (used with --ai)")
    p.add_argument("--model", help="model ID for every AI step (needed for the gemini and free-local presets)")
    p.add_argument("--non-interactive", action="store_true")
    p.add_argument("--force", action="store_true", help="overwrite an existing config")
    p.set_defaults(func=cmd_init)

    p = with_config(sub.add_parser("doctor", help="check config, secrets, AI logins and (with --feeds) every feed"))
    p.add_argument("--no-ai", action="store_true", help="skip the tiny test call to each AI model")
    p.add_argument("--feeds", action="store_true", help="also fetch every configured feed once")
    p.set_defaults(func=cmd_doctor)

    for name, helptext in (("run", "fetch, score, brief and deliver (what the scheduler runs)"),):
        p = with_config(sub.add_parser(name, help=helptext))
        p.add_argument(
            "--dry-run",
            action="store_true",
            help="write only the preview HTML; send nothing, write no Markdown or site, remember nothing",
        )
        p.add_argument("--force", action="store_true", help="run even if today is not a scheduled day")
        p.add_argument("--since", help="start date YYYY-MM-DD for API sources (default: last successful run)")
        p.add_argument("-v", "--verbose", action="store_true")
        p.set_defaults(func=cmd_run)

    p = with_config(sub.add_parser("preview", help="a full run that sends nothing; writes the HTML preview"))
    p.add_argument("--since")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_preview)

    p = with_config(sub.add_parser("add", help="brief specific papers: DOI, arXiv ID or title:<words>"))
    p.add_argument("ids", nargs="*")
    p.add_argument("--file", help="text file with one ID per line (# starts a comment)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("sources", help="list or check the feeds in the built-in packs")
    p.add_argument("action", choices=["list", "check"])
    p.add_argument("--pack")
    p.set_defaults(func=cmd_sources)

    sub.add_parser("packs", help="list the source packs").set_defaults(func=cmd_packs)

    p = sub.add_parser("models", help="list presets, or the models a provider offers")
    p.add_argument("provider", nargs="?")
    p.set_defaults(func=cmd_models)

    with_config(sub.add_parser("cost", help="estimate AI usage for one run")).set_defaults(func=cmd_cost)
    p = with_config(sub.add_parser("config", help="print the full resolved config"))
    p.add_argument("--data-dir", action="store_true", help="print only the folder that holds the run state")
    p.add_argument("--markdown-dir", action="store_true", help="print only the Markdown folder (empty if off)")
    p.set_defaults(func=cmd_config)

    p = with_config(sub.add_parser("schedule", help="install, remove, show or check the OS schedule"))
    p.add_argument("action", choices=["install", "remove", "status", "show"])
    p.set_defaults(func=cmd_schedule)

    p = with_config(sub.add_parser("secret", help="store, check, delete or list secrets (OS keyring)"))
    p.add_argument("action", choices=["set", "check", "delete", "list"])
    p.add_argument("name", nargs="?", help="e.g. PAPERBRIEF_SMTP_PASSWORD, OPENAI_API_KEY")
    p.set_defaults(func=cmd_secret)

    p = sub.add_parser("demo", help="write a sample digest from bundled data (no network, no AI account)")
    p.add_argument("--dir", help="folder for the sample (default: a new temporary folder)")
    p.add_argument("--open", action="store_true", help="open it in the browser")
    p.set_defaults(func=cmd_demo)

    p = with_config(sub.add_parser("open", help="open the newest digest or preview in the browser"))
    p.add_argument("--print", dest="print_only", action="store_true", help="only print its path")
    p.set_defaults(func=cmd_open)
    return ap


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        sys.exit(args.func(args))
    except ConfigError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


__all__ = ["main", "build_parser", "SET_ME"]
