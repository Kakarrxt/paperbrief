"""Send a rendered digest to every enabled channel. One failing channel does not stop the others."""

from __future__ import annotations

import json
import logging
import smtplib
import ssl
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

import httpx

from paperbrief import render
from paperbrief.config.loader import Settings
from paperbrief.config.schema import Email
from paperbrief.secrets import get, scrub

log = logging.getLogger(__name__)
SMTP_PRESETS = {"gmail": ("smtp.gmail.com", 465), "outlook": ("smtp.office365.com", 587)}


class DeliveryError(RuntimeError):
    pass


def _smtp(cfg: Email, subject: str, text: str, html: str | None) -> None:
    host, port = (cfg.host, cfg.port) if cfg.smtp_preset == "custom" else SMTP_PRESETS[cfg.smtp_preset]
    host, port = cfg.host or host, cfg.port or port
    if not host or not port:
        raise DeliveryError("delivery.email: set host and port for smtp_preset 'custom'")
    user = cfg.username or cfg.sender
    password = get(cfg.password_env)
    if not (user and password and cfg.to):
        raise DeliveryError(f"delivery.email needs sender/username, to, and the secret {cfg.password_env}")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, f"PaperBrief <{cfg.sender or user}>", ", ".join(cfg.to)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    for attempt in range(5):
        try:
            if port == 465:
                with smtplib.SMTP_SSL(host, port, timeout=60, context=ssl.create_default_context()) as s:
                    s.login(user, password)
                    s.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=60) as s:
                    s.starttls(context=ssl.create_default_context())
                    s.login(user, password)
                    s.send_message(msg)
            return
        except smtplib.SMTPAuthenticationError:
            raise DeliveryError("email login failed: check the username and app password") from None
        except (OSError, smtplib.SMTPException):
            if attempt == 4:
                raise
            time.sleep(60)


def _resend(cfg: Email, subject: str, text: str, html: str | None) -> None:
    key = get(cfg.resend_key_env)
    if not (key and cfg.sender and cfg.to):
        raise DeliveryError(f"delivery.email (resend) needs sender, to, and the secret {cfg.resend_key_env}")
    r = httpx.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {key}"},
        timeout=60,
        json={
            "from": f"PaperBrief <{cfg.sender}>",
            "to": cfg.to,
            "subject": subject,
            "text": text,
            "html": html or text,
        },
    )
    if r.status_code >= 300:
        raise DeliveryError(f"Resend answered {r.status_code}: {r.text[:200]}")


def send_email(cfg: Email, subject: str, text: str, html: str | None = None) -> None:
    (_resend if cfg.method == "resend" else _smtp)(cfg, subject, text, html)


def _post(url: str, payload: dict) -> None:
    r = httpx.post(url, json=payload, timeout=60)
    if r.status_code >= 300:
        raise DeliveryError(f"webhook answered {r.status_code}: {r.text[:200]}")


def _chunks(text: str, size: int) -> list[str]:
    """Split on line breaks into parts of at most `size` characters; a longer line is cut. No empty parts."""
    out: list[str] = []
    cur = ""
    for line in text.split("\n"):
        for piece in [line[i : i + size - 1] for i in range(0, len(line), size - 1)] or [""]:
            if len(cur) + len(piece) + 1 > size:
                if cur.strip():
                    out.append(cur)
                cur = ""
            cur += piece + "\n"
    return out + [cur] if cur.strip() else out


def send_chat(st: Settings, body: str) -> list[str]:
    d, done = st.config.delivery, []
    if d.slack.enabled:
        _post(get(d.slack.url_env) or _missing(d.slack.url_env), {"text": body})
        done.append("slack")
    if d.discord.enabled:
        url = get(d.discord.url_env) or _missing(d.discord.url_env)
        for part in _chunks(body, 1900):
            _post(url, {"content": part})
        done.append("discord")
    if d.telegram.enabled:
        token, chat = get(d.telegram.token_env), get(d.telegram.chat_id_env)
        if not (token and chat):
            _missing(f"{d.telegram.token_env} and {d.telegram.chat_id_env}")
        for part in _chunks(body, 3900):
            _post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                {"chat_id": chat, "text": part, "disable_web_page_preview": True},
            )
        done.append("telegram")
    return done


def _missing(name: str) -> str:
    raise DeliveryError(f"missing secret {name}")


def write_markdown(st: Settings, ctx: dict) -> Path:
    folder = st.out_path(st.config.delivery.markdown.folder)
    path, n = folder / f"{ctx['day']} {ctx['title']}.md", 2
    while path.exists():
        path, n = folder / f"{ctx['day']} {ctx['title']} ({n}).md", n + 1
    path.write_text(render.markdown(ctx))
    return path


def write_site(st: Settings, ctx: dict) -> Path:
    cfg = st.config.delivery.site
    folder = st.out_path(cfg.folder)
    page = folder / f"{ctx['day']}.html"
    page.write_text(render.site_html(ctx))
    (folder / "index.html").write_text(render.site_html(ctx))
    index = folder / "digests.json"
    items = json.loads(index.read_text()) if index.exists() else []
    summary = "; ".join(ctx["glance"].get("themes", [])) or f"{ctx['count']} papers"
    items = [i for i in items if i["file"] != page.name]
    items.insert(
        0,
        {
            "file": page.name,
            "title": f"{ctx['title']} · {ctx['day']}",
            "summary": summary,
            "pub_date": format_datetime(datetime.now().astimezone()),
        },
    )
    items = items[:60]
    index.write_text(json.dumps(items, indent=1))
    if cfg.rss:
        (folder / "feed.xml").write_text(render.rss(items, cfg.title, cfg.base_url))
    return page


def deliver(st: Settings, ctx: dict, dry_run: bool = False) -> tuple[list[str], list[str]]:
    """Returns (channels done, channel errors). A dry run writes only the preview HTML.

    ctx["added"] marks papers from `paperbrief add`: they get their own preview file and stay off the daily site.
    """
    d = st.config.delivery
    done: list[str] = []
    errors: list[str] = []
    html, txt = render.email_html(ctx), render.text(ctx)
    added = ctx.get("added", False)
    preview = st.dir("out") / f"{ctx['day']}{' added' if added else ''}.html"
    preview.write_text(html)
    done.append(f"preview:{preview}")
    if dry_run:
        # A preview never touches the Markdown folder (often a notes vault) or a served site.
        return done, errors
    if d.markdown.enabled:
        done.append(f"markdown:{write_markdown(st, ctx)}")
    if d.site.enabled and not added:
        done.append(f"site:{write_site(st, ctx)}")
    subject = f"{ctx['title']}: {ctx['count']} papers · {datetime.now():%a %d %b}"
    if d.email.enabled:
        try:
            send_email(d.email, subject, txt, html)
            done.append("email")
        except Exception as exc:
            errors.append(f"email: {exc}")
    try:
        done += send_chat(st, render.chat(ctx))
    except Exception as exc:
        errors.append(f"chat: {exc}")
    return done, errors


def notify_failure(st: Settings, title: str, body: str) -> None:
    body = scrub(body)
    d = st.config.delivery
    if not d.notify_on_failure:
        return
    if d.email.enabled:
        try:
            send_email(d.email, title, body)
            return
        except Exception as exc:
            log.error("failure email not sent: %s", exc)
    try:
        send_chat(st, f"{title}\n{body[:1500]}")
    except Exception as exc:
        log.error("failure notice not sent: %s", exc)
