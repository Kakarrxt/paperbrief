"""Command line: paperbrief <command>. Run `paperbrief --help` for the list."""

from __future__ import annotations

import argparse
import getpass
import json
import shutil
import subprocess
import sys
from datetime import date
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

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _settings(args) -> Settings:
    st = loader.load(getattr(args, "config", None))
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
    cfg_path.write_text(env.get_template("template.yaml.j2").render(**values))
    if not (target / "profile.md").exists() or force:
        (target / "profile.md").write_text(profile.strip() + "\n")
    env_file = target / ".env"
    if not env_file.exists():
        example = Path(__file__).resolve().parent / "data" / "env.example"
        env_file.write_text(
            example.read_text() if example.exists() else "# Put secrets here (never commit this file)\n"
        )
        env_file.chmod(0o600)
    gi = target / ".gitignore"
    if not gi.exists():
        gi.write_text(".env\npaperbrief-data/\n")
    print(f"\nWrote {cfg_path}, profile.md, .env and .gitignore in {target}")


def cmd_init(args) -> int:
    packs = loader.list_packs()
    target = Path(args.dir).expanduser().resolve()
    values: dict[str, Any] = {
        "reader_level": "researcher",
        "language": "English",
        "keywords": {},
        "authors": [],
        "packs": [],
        "preset": args.preset or "subscription-cli",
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
        print("\nModel presets:")
        for name, note in PRESET_NOTES.items():
            print(f"  {name:17} {note}")
        values["preset"] = _choose("Preset?", list(PRESETS), values["preset"])
        if values["preset"] in ("gemini", "free-local"):
            model = _ask("Model ID for every stage (see `paperbrief models`)", "")
            if model:
                prefix = "gemini/" if values["preset"] == "gemini" else "ollama/"
                m = model if model.startswith(prefix) else prefix + model
                values["stage_overrides"] = "\n".join(f'  {s}: {{model: "{m}"}}' for s in ("rank", "brief", "overview"))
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
    if args.ai:
        values, profile = _ai_profile(args, values, profile, packs)
    _write_config(target, values, profile, args.force)
    print(
        "\nNext steps:\n  1. Edit profile.md (who you are, what you need).\n  2. paperbrief doctor\n"
        "  3. paperbrief preview\n  4. paperbrief schedule install"
    )
    return 0


def _ai_profile(args, values: dict, profile: str, packs: dict) -> tuple[dict, str]:
    from paperbrief.config.schema import Config, Models
    from paperbrief.pipeline.ai import draft_profile
    from paperbrief.sources.resolve import resolve

    cfg = Config(models=Models(preset=values["preset"]))
    st = Settings(
        cfg, Path(args.dir).resolve() / "paperbrief.yaml", Path(args.dir).resolve(), "", loader._stages(cfg), []
    )
    seeds = []
    with net.client() as http:
        for ident in args.seeds or []:
            try:
                seeds.append(resolve(ident, http))
            except Exception as exc:
                print(f"could not look up {ident}: {exc}")
    print(f"Asking the AI to draft your profile from your description and {len(seeds)} papers...")
    draft = draft_profile(st, Ledger(), args.ai, seeds, list(packs))
    values["keywords"] = {k["name"].replace(" ", "_").lower(): k["terms"] for k in draft.get("keywords", [])}
    values["authors"] = draft.get("authors", [])
    values["packs"] = sorted(set(values["packs"]) | set(draft.get("packs", [])))
    return values, draft.get("description", profile)


# ---------------------------------------------------------------- checks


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
                print(f"ai {s.provider}/{s.model}: FAIL ({exc})")
    if args.feeds:
        with net.client(30) as http:
            for f in st.feeds:
                try:
                    count = len(fetch_one(f, http, date.today()))
                    print(f"feed {f.name}: ok ({count} items)")
                except Exception as exc:
                    ok = False
                    print(f"feed {f.name}: FAIL ({type(exc).__name__}: {exc})")
    for w in sched.warnings(st):
        print(f"note: {w}")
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
                    n = len(fetch_one(f, http, date.today()))
                    print(f"  ok   {n:4d}  {f.name}")
                except Exception as exc:
                    bad += 1
                    print(f"  FAIL       {f.name}: {type(exc).__name__}: {str(exc)[:120]}")
    if args.action == "check":
        print(f"\n{bad} failing feed(s)")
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
    from paperbrief.store import RunLock, Store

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
                print(f"could not look up {i}: {exc}")
    if not papers:
        return 1
    ledger = runner.ledger_for(st)
    try:
        ranked = ai.rank(papers, st, ledger, floor=0)
        glance, notes = runner.analyse(st, ledger, ranked)
    except AuthError as exc:
        print(exc)
        return 2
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
                done, errs = deliver.publish(st, Store(st.dir("state") / "seen.sqlite"), ctx, ranked)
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


def cmd_secret(args) -> int:
    from paperbrief import secrets

    if args.action == "set":
        value = getpass.getpass(f"Value for {args.name} (input hidden): ")
        if secrets.put(args.name, value):
            print(f"Stored {args.name} in the OS keyring.")
            return 0
        print("Keyring not available. Install it (pip install 'paperbrief[keyring]') or put the value in .env.")
        return 1
    print(f"{args.name}: {'set' if secrets.get(args.name) else 'not set'}")
    return 0


def cmd_config(args) -> int:
    st = _settings(args)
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
    with_config(sub.add_parser("config", help="print the full resolved config")).set_defaults(func=cmd_config)

    p = with_config(sub.add_parser("schedule", help="install, remove, show or check the OS schedule"))
    p.add_argument("action", choices=["install", "remove", "status", "show"])
    p.set_defaults(func=cmd_schedule)

    p = sub.add_parser("secret", help="store or check a secret in the OS keyring")
    p.add_argument("action", choices=["set", "check"])
    p.add_argument("name", help="e.g. PAPERBRIEF_SMTP_PASSWORD, OPENAI_API_KEY")
    p.set_defaults(func=cmd_secret)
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
