"""Find, load and resolve the config into what a run needs."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from paperbrief.config.schema import Config, Feed, Stage
from paperbrief.llm.presets import PRESETS, SET_ME

PACK_DIR = Path(__file__).resolve().parent.parent / "packs"
STAGES = ("rank", "brief", "edit", "overview")
CONFIG_NAMES = ("paperbrief.yaml", "paperbrief.yml")


class ConfigError(RuntimeError):
    pass


def find_config(explicit: str | None = None) -> Path:
    chosen = explicit or os.environ.get("PAPERBRIEF_CONFIG")
    if chosen:
        # A named config is authoritative: never fall back to another profile (a scheduled job could mail the wrong one).
        path = Path(chosen).expanduser()
        if not path.is_file():
            raise ConfigError(f"Config not found: {path}")
        return path.resolve()
    candidates = [Path.cwd() / n for n in CONFIG_NAMES]
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "paperbrief"
    candidates += [xdg / n for n in CONFIG_NAMES]
    for c in candidates:
        if c.expanduser().is_file():
            return c.expanduser().resolve()
    tried = "\n  ".join(str(c) for c in candidates)
    raise ConfigError(f"No config found. Run `paperbrief init`, or pass --config. Looked in:\n  {tried}")


def state_owner(db: Path) -> str | None:
    """The config file name recorded in a state file; '' if it records none (0.x or never claimed), None if absent."""
    if not db.is_file():
        return None
    try:
        con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT value FROM meta WHERE name = 'owner'").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return ""
    return row[0] if row else ""


def default_data_dir(path: Path) -> Path:
    """paperbrief-data/ next to the config, unless another config file there already owns it.

    The first config to run claims the folder (an upgrade from 0.x keeps its history). Any other config gets its
    own paperbrief-data-<file name>/, so two profiles never share seen papers, held papers or queued digests.
    The owner is the file name, not the full path, so moving the folder keeps the link.
    """
    shared = path.parent / "paperbrief-data"
    owner = state_owner(shared / "state" / "seen.sqlite")
    if owner == path.name or owner == "" or (owner is None and path.name in CONFIG_NAMES):
        return shared
    return path.parent / f"paperbrief-data-{path.name}"


def load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if value.strip():
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def list_packs() -> dict[str, dict]:
    return {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(PACK_DIR.glob("*.yaml"))}


@dataclass
class Settings:
    config: Config
    path: Path
    data_dir: Path
    profile_text: str
    stages: dict[str, Stage]
    feeds: list[Feed]
    warnings: list[str] = field(default_factory=list)

    def dir(self, name: str) -> Path:
        d = self.data_dir / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def out_path(self, folder: str) -> Path:
        p = Path(folder).expanduser()
        if not p.is_absolute():
            p = self.path.parent / p
        p.mkdir(parents=True, exist_ok=True)
        return p


def _stages(cfg: Config) -> dict[str, Stage]:
    base = PRESETS.get(cfg.models.preset or "", {}) if cfg.models.preset else {}
    if cfg.models.preset and cfg.models.preset not in PRESETS:
        raise ConfigError(f"Unknown models.preset '{cfg.models.preset}'. Choose one of: {', '.join(PRESETS)}")
    out = {}
    for name in STAGES:
        merged = dict(base.get(name, {}))
        own = getattr(cfg.models, name)
        if own is not None:
            merged.update(own.model_dump(exclude_unset=True))
        if merged and "provider" not in merged and merged.get("enabled", True):
            raise ConfigError(
                f"models.{name} sets no provider and no models.preset gives one. Set models.{name}.provider "
                "(claude-cli, codex-cli, litellm or mock) or models.preset."
            )
        out[name] = Stage(**merged) if merged else Stage(provider="none", model="none", enabled=False)
    for required in ("rank", "brief"):
        if out[required].provider == "none" or not out[required].enabled:
            raise ConfigError(f"models.{required} needs a provider (or set models.preset).")
    return out


def _feeds(cfg: Config) -> tuple[list[Feed], list[str]]:
    packs = list_packs()
    feeds: list[Feed] = []
    warnings = []
    for name in cfg.sources.packs:
        if name not in packs:
            raise ConfigError(f"Unknown pack '{name}'. Available: {', '.join(packs)}")
        feeds += [Feed(**f) for f in packs[name].get("feeds", [])]
    feeds += cfg.sources.feeds
    for j in cfg.sources.journals:
        if j.replace("-", "").isdigit() or (len(j) == 9 and j[4] == "-"):
            feeds.append(Feed(name=f"Journal {j}", type="crossref", issn=j))
        else:
            feeds.append(Feed(name=j, type="crossref", query=j))
    seen, unique, names = set(), [], set()
    for f in feeds:
        key = (f.type, f.url, f.issn, f.prefix, f.query, f.server, tuple(f.categories), tuple(f.filters))
        if key in seen or f.name in cfg.sources.disable or not f.enabled:
            continue
        seen.add(key)
        if f.name in names:
            # Checkpoints and failure counts are kept by name, so two different feeds must not share one.
            n = 2
            while f"{f.name} ({n})" in names:
                n += 1
            warnings.append(f"two different feeds are named '{f.name}'; the second is called '{f.name} ({n})'")
            f = f.model_copy(update={"name": f"{f.name} ({n})"})
        names.add(f.name)
        unique.append(f)
    if not unique:
        warnings.append("No sources: add sources.packs or sources.feeds.")
    return unique, warnings


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _no_duplicates(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise ConfigError(
                f"duplicate key '{key}' (line {key_node.start_mark.line + 1}): YAML would silently keep only the last one"
            )
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


def _drop_empty(node):
    # A key left empty in YAML (e.g. `keywords:`) means "use the default", not "null".
    if isinstance(node, dict):
        return {k: _drop_empty(v) for k, v in node.items() if v is not None}
    if isinstance(node, list):
        return [_drop_empty(v) for v in node if v is not None]
    return node


def load(explicit: str | None = None) -> Settings:
    path = find_config(explicit)
    load_env_file(path.parent / ".env")
    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader) or {}  # noqa: S506 (safe loader subclass)
        cfg = Config(**_drop_empty(raw))
    except ValidationError as e:
        lines = [f"  {'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
        raise ConfigError(f"Config problems in {path}:\n" + "\n".join(lines)) from None
    except yaml.YAMLError as e:
        raise ConfigError(f"{path} is not valid YAML: {e}") from None

    profile = cfg.profile.description
    if cfg.profile.description_file:
        pf = (path.parent / cfg.profile.description_file).expanduser()
        if not pf.is_file():
            raise ConfigError(f"profile.description_file not found: {pf}")
        profile = (profile + "\n\n" + pf.read_text(encoding="utf-8")).strip()

    stages = _stages(cfg)
    warnings = []
    for name, st in stages.items():
        if st.enabled and SET_ME in st.model:
            raise ConfigError(f"models.{name}.model is not set. Run `paperbrief models` to list choices.")
    if not profile.strip():
        warnings.append("profile is empty: briefs cannot say why a paper matters to you.")
    feeds, feed_warn = _feeds(cfg)
    # 0.x configs wrote `data_dir: paperbrief-data` explicitly; treat that like the default, so the folder's owner
    # rule still keeps two profiles in one folder apart.
    explicit = (
        cfg.storage.data_dir if cfg.storage.data_dir not in (None, "paperbrief-data", "paperbrief-data/") else None
    )
    data_dir = Path(explicit).expanduser() if explicit else default_data_dir(path)
    if not data_dir.is_absolute():
        data_dir = path.parent / data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(cfg, path, data_dir, profile, stages, feeds, warnings + feed_warn)
