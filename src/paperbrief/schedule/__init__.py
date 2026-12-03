"""Install the daily or weekly run with the OS scheduler: launchd (macOS), systemd or cron (Linux), Task Scheduler (Windows)."""

from __future__ import annotations

import hashlib
import html
import os
import platform
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from paperbrief.config.loader import Settings

LEGACY_LABEL = "com.paperbrief.run"  # 0.x: one schedule per machine
DAY_NUM = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
DAY_SYSTEMD = {"mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri", "sat": "Sat", "sun": "Sun"}
PROTECTED = ("Documents", "Desktop", "Downloads")


def job_id(st: Settings) -> str:
    """Short id from the config path, so each config gets its own schedule."""
    return hashlib.sha1(str(st.path.resolve()).encode()).hexdigest()[:8]


def label(st: Settings) -> str:
    return f"com.paperbrief.run.{job_id(st)}"


def unit(st: Settings) -> str:
    return f"paperbrief-{job_id(st)}"


def cron_mark(st: Settings) -> str:
    return f"# paperbrief:{job_id(st)}"


def _ours(line: str, st: Settings) -> bool:
    # 0.x lines end with "# paperbrief" and hold the config path; newer lines carry the job id.
    return cron_mark(st) in line or (line.rstrip().endswith("# paperbrief") and str(st.path) in line)


def run_days(st: Settings) -> list[str]:
    s = st.config.schedule
    return [s.weekly_day] if s.frequency == "weekly" else list(s.days)


def command(st: Settings) -> list[str]:
    return [sys.executable, "-m", "paperbrief", "run", "--config", str(st.path)]


def backend(st: Settings) -> str:
    b = st.config.schedule.backend
    if b != "auto":
        return b
    system = platform.system()
    if system == "Darwin":
        return "launchd"
    if system == "Windows":
        return "windows"
    return "systemd" if shutil.which("systemctl") else "cron"


def _path_env() -> str:
    dirs = {str(Path(sys.executable).parent)}
    for tool in ("claude", "codex", "ollama"):
        found = shutil.which(tool)
        if found:
            dirs.add(str(Path(found).parent))
    return ":".join(sorted(dirs) + ["/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin"])


def launchd_plist(st: Settings) -> bytes:
    times = [t.split(":") for t in st.config.schedule.times]
    intervals = [{"Weekday": DAY_NUM[d], "Hour": int(h), "Minute": int(m)} for d in run_days(st) for h, m in times]
    logs = st.dir("logs")
    return plistlib.dumps(
        {
            "Label": label(st),
            "ProgramArguments": command(st),
            "StartCalendarInterval": intervals,
            "WorkingDirectory": str(st.path.parent),
            "EnvironmentVariables": {"PATH": _path_env()},
            "StandardOutPath": str(logs / "scheduler.out"),
            "StandardErrorPath": str(logs / "scheduler.err"),
        }
    )


def systemd_units(st: Settings) -> tuple[str, str]:
    days = ",".join(DAY_SYSTEMD[d] for d in run_days(st))
    cmd = " ".join(f'"{c}"' if " " in c else c for c in command(st))
    service = (
        f"[Unit]\nDescription=PaperBrief digest\nWants=network-online.target\nAfter=network-online.target\n\n"
        f"[Service]\nType=oneshot\nWorkingDirectory={st.path.parent}\nEnvironment=PATH={_path_env()}\nExecStart={cmd}\n"
    )
    calendars = "\n".join(f"OnCalendar={days} *-*-* {t}:00" for t in st.config.schedule.times)
    timer = f"[Unit]\nDescription=PaperBrief schedule\n\n[Timer]\n{calendars}\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n"
    return service, timer


def cron_lines(st: Settings) -> list[str]:
    days = ",".join(str(DAY_NUM[d]) for d in run_days(st))
    cmd = " ".join(f'"{c}"' for c in command(st))
    log = st.dir("logs") / "scheduler.log"
    out = []
    for t in st.config.schedule.times:
        h, m = t.split(":")
        out.append(
            f'{int(m)} {int(h)} * * {days} cd "{st.path.parent}" && PATH="{_path_env()}" {cmd} >> "{log}" 2>&1  '
            f"{cron_mark(st)}"
        )
    return out


def windows_commands(st: Settings) -> list[list[str]]:
    days = ",".join(d.upper() for d in run_days(st))
    tr = " ".join(f'"{c}"' for c in command(st))
    return [
        [
            "schtasks",
            "/Create",
            "/F",
            "/SC",
            "WEEKLY",
            "/D",
            days,
            "/ST",
            t,
            "/TN",
            f"PaperBrief {job_id(st)} {t.replace(':', '')}",
            "/TR",
            tr,
        ]
        for t in st.config.schedule.times
    ]


def warnings(st: Settings) -> list[str]:
    out = []
    if platform.system() == "Darwin" and any(part in PROTECTED for part in st.path.parts):
        out.append(
            "Your config is inside a macOS protected folder (Documents/Desktop/Downloads). Background jobs "
            "may be blocked by a privacy prompt. Move the config folder, e.g. to ~/paperbrief-config."
        )
    if platform.system() == "Darwin":
        out.append(
            "macOS sleeps when the lid closes. Keep it plugged in, or use an app such as Amphetamine to stay "
            "awake at run time. A missed run catches up when the Mac wakes."
        )
    return out


def _launchd_path(name: str) -> Path:
    return Path.home() / "Library/LaunchAgents" / f"{name}.plist"


def _legacy_plist_is_ours(st: Settings) -> bool:
    old = _launchd_path(LEGACY_LABEL)
    try:
        return str(st.path) in plistlib.loads(old.read_bytes()).get("ProgramArguments", [])
    except Exception:
        return False


def _legacy_systemd(st: Settings) -> None:
    """Remove the 0.x unit (paperbrief.timer) when it runs this config."""
    unit_dir = Path.home() / ".config/systemd/user"
    service = unit_dir / "paperbrief.service"
    try:
        text = service.read_text(encoding="utf-8")
    except OSError:
        return
    if _runs_config(text, st):
        subprocess.run(["systemctl", "--user", "disable", "--now", "paperbrief.timer"], capture_output=True)
        for name in ("paperbrief.service", "paperbrief.timer"):
            (unit_dir / name).unlink(missing_ok=True)


def _runs_config(command_text: str, st: Settings) -> bool:
    """True if a scheduler command runs exactly this config: the argument after --config equals its path."""
    for line in command_text.splitlines():
        line = line.strip()
        if line.startswith("#") or ("=" in line.split(" ", 1)[0] and not line.startswith("ExecStart=")):
            continue  # a comment, or another systemd key
        try:
            words = shlex.split(line.removeprefix("ExecStart="), posix=os.name != "nt")
        except ValueError:
            continue
        words = [w.strip('"') for w in words]
        if "--config" in words[:-1] and words[words.index("--config") + 1] == str(st.path):
            return True
    return False


def _legacy_windows_tasks(st: Settings) -> list[str]:
    """0.x task names ('PaperBrief HHMM') whose command runs exactly this config."""
    r = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"], capture_output=True, text=True)
    names = {line.split('","')[0].strip('"').lstrip("\\") for line in r.stdout.splitlines() if line.strip()}
    found = []
    for name in sorted(n for n in names if re.fullmatch(r"PaperBrief \d{4}", n)):
        # The XML form names the command the same way in every Windows language.
        xml = subprocess.run(["schtasks", "/Query", "/TN", name, "/XML"], capture_output=True, text=True).stdout
        parts = re.findall(r"<(?:Command|Arguments)>(.*?)</(?:Command|Arguments)>", xml, re.S)
        command = " ".join(html.unescape(part) for part in parts)
        if command and _runs_config(command, st):
            found.append(name)
    return found


def _windows_tasks(st: Settings) -> list[str]:
    """Names of this config's tasks in Task Scheduler, including ones for times no longer configured."""
    r = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"], capture_output=True, text=True)
    prefix = f"PaperBrief {job_id(st)} "
    names = {line.split('","')[0].strip('"').lstrip("\\") for line in r.stdout.splitlines() if line.strip()}
    return sorted(n for n in names if n.startswith(prefix))


def install(st: Settings) -> str:
    b = backend(st)
    if b == "launchd":
        dest = _launchd_path(label(st))
        dest.parent.mkdir(parents=True, exist_ok=True)
        uid = str(os.getuid())
        if _legacy_plist_is_ours(st):
            subprocess.run(
                ["launchctl", "bootout", f"gui/{uid}", str(_launchd_path(LEGACY_LABEL))], capture_output=True
            )
            _launchd_path(LEGACY_LABEL).unlink(missing_ok=True)
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(dest)], capture_output=True)
        dest.write_bytes(launchd_plist(st))
        subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(dest)], check=True)
        return f"launchd job installed: {dest}"
    if b == "systemd":
        _legacy_systemd(st)
        unit_dir = Path.home() / ".config/systemd/user"
        unit_dir.mkdir(parents=True, exist_ok=True)
        service, timer = systemd_units(st)
        (unit_dir / f"{unit(st)}.service").write_text(service, encoding="utf-8")
        (unit_dir / f"{unit(st)}.timer").write_text(timer, encoding="utf-8")
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "--user", "enable", "--now", f"{unit(st)}.timer"], check=True)
        return (
            f"systemd user timer installed: {unit(st)}.timer "
            "(run `loginctl enable-linger $USER` to run while logged out)"
        )
    if b == "cron":
        kept = [line for line in _read_crontab().splitlines() if not _ours(line, st)]
        subprocess.run(["crontab", "-"], input="\n".join(kept + cron_lines(st)) + "\n", text=True, check=True)
        return "cron entries installed (crontab -l to see them)"
    if b == "windows":
        for name in _windows_tasks(st) + _legacy_windows_tasks(st):
            subprocess.run(["schtasks", "/Delete", "/F", "/TN", name], capture_output=True)
        for cmd in windows_commands(st):
            subprocess.run(cmd, check=True)
        return f"Windows scheduled task(s) created (Task Scheduler > PaperBrief {job_id(st)})"
    return "GitHub Actions: copy templates/github-actions/paperbrief.yml into .github/workflows/ of your repo (see docs/scheduling.md)."


def _read_crontab() -> str:
    """The current crontab. Refuses to go on if it cannot be read, so other jobs are never overwritten."""
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if r.returncode != 0 and "no crontab" not in r.stderr.lower():
        raise RuntimeError(f"could not read the crontab, so it was not changed: {r.stderr.strip()}")
    return r.stdout if r.returncode == 0 else ""


def remove(st: Settings) -> str:
    b = backend(st)
    if b == "launchd":
        names = [label(st)] + ([LEGACY_LABEL] if _legacy_plist_is_ours(st) else [])
        for name in names:
            subprocess.run(
                ["launchctl", "bootout", f"gui/{os.getuid()}", str(_launchd_path(name))], capture_output=True
            )
            _launchd_path(name).unlink(missing_ok=True)
        return "launchd job removed"
    if b == "systemd":
        _legacy_systemd(st)
        subprocess.run(["systemctl", "--user", "disable", "--now", f"{unit(st)}.timer"], capture_output=True)
        for name in (f"{unit(st)}.service", f"{unit(st)}.timer"):
            (Path.home() / ".config/systemd/user" / name).unlink(missing_ok=True)
        return "systemd timer removed"
    if b == "cron":
        kept = [line for line in _read_crontab().splitlines() if not _ours(line, st)]
        subprocess.run(["crontab", "-"], input="\n".join(kept) + "\n", text=True, check=True)
        return "cron entries removed"
    if b == "windows":
        for name in _windows_tasks(st) + _legacy_windows_tasks(st):
            subprocess.run(["schtasks", "/Delete", "/F", "/TN", name], capture_output=True)
        return "Windows task(s) removed"
    return "Remove the workflow file from your repo."


def status(st: Settings) -> str:
    b = backend(st)
    days = ", ".join(run_days(st))
    times = ", ".join(st.config.schedule.times)
    head = f"backend: {b}\nruns on: {days} at {times} (this machine's local time)"
    if b == "launchd":
        r = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{label(st)}"], capture_output=True, text=True)
        return head + (
            "\ninstalled: yes" if r.returncode == 0 else "\ninstalled: no (run `paperbrief schedule install`)"
        )
    if b == "systemd":
        r = subprocess.run(
            ["systemctl", "--user", "list-timers", f"{unit(st)}.timer", "--no-pager"], capture_output=True, text=True
        )
        return head + "\n" + (r.stdout.strip() or "installed: no")
    if b == "cron":
        r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
        lines = [line for line in r.stdout.splitlines() if _ours(line, st)]
        return head + "\n" + ("\n".join(lines) if lines else "installed: no")
    return head
