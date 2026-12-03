"""Leak gate: the repository must not contain private paths, personal identifiers or secrets."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Generic patterns only. Personal names and internal terms live in a local, git-ignored file
# `.private-patterns` (one regex per line), so the guard itself never publishes them.
FORBIDDEN = [r"/Users/[a-z]+", r"/home/[a-z]+/"]
LOCAL = ROOT / ".private-patterns"
if LOCAL.is_file():
    FORBIDDEN += [
        ln.strip() for ln in LOCAL.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")
    ]
SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9]{20,}",
    r"sk-ant-[A-Za-z0-9-]{20,}",
    r"AIza[0-9A-Za-z_-]{30,}",
    r"ghp_[A-Za-z0-9]{30,}",
    r"xox[bp]-[A-Za-z0-9-]{20,}",
    r"hooks\.slack\.com/services/T[A-Z0-9]+/",
]
EMAIL_ALLOWED_IN = {"pyproject.toml", "CITATION.cff", "SECURITY.md"}
MAINTAINER_DOMAIN = (
    LOCAL.read_text(encoding="utf-8").split("domain:", 1)[1].split()[0]
    if LOCAL.is_file() and "domain:" in LOCAL.read_text(encoding="utf-8")
    else ""
)
SKIP = {"LICENSE", "CODE_OF_CONDUCT.md", ".private-patterns"}


def tracked_files():
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True
    )
    files = (
        [ROOT / f for f in out.stdout.splitlines()]
        if out.returncode == 0
        else [p for p in ROOT.rglob("*") if p.is_file()]
    )
    return [
        f
        for f in files
        if f.is_file() and f.name not in SKIP and ".venv" not in f.parts and f.suffix not in {".png", ".gif", ".ico"}
    ]


def test_no_private_strings():
    hits = []
    for f in tracked_files():
        text = f.read_text(encoding="utf-8", errors="ignore")
        for pat in FORBIDDEN:
            for m in re.finditer(pat, text):
                hits.append(f"{f.relative_to(ROOT)}: {m.group(0)}")
    assert not hits, "private strings found:\n" + "\n".join(hits)


def test_no_secrets():
    hits = [
        f"{f.relative_to(ROOT)}: {pat}"
        for f in tracked_files()
        for pat in SECRET_PATTERNS
        if re.search(pat, f.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert not hits, hits


def test_maintainer_email_only_where_chosen():
    hits = [
        str(f.relative_to(ROOT))
        for f in tracked_files()
        if MAINTAINER_DOMAIN
        and MAINTAINER_DOMAIN in f.read_text(encoding="utf-8", errors="ignore")
        and f.name not in EMAIL_ALLOWED_IN
    ]
    assert not hits, hits


def test_no_env_or_config_files_tracked():
    names = {f.name for f in tracked_files()}
    assert ".env" not in names and "paperbrief.yaml" not in names
