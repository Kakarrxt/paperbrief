"""Write and send a rendered digest. Each channel is sent on its own; a failed one is retried from the outbox."""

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
from paperbrief.models import Paper
from paperbrief.secrets import get, scrub
from paperbrief.store import OUTBOX_DAYS, Store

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


def _slack_text(body: str) -> str:
    # Slack reads <...> as links and mentions (<!channel>); paper titles must stay plain text.
    return body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _missing(name: str) -> str:
    raise DeliveryError(f"missing secret {name}")


CHAT = ("slack", "discord", "telegram")


def channels(st: Settings) -> list[str]:
    """The enabled channels that send outside this machine."""
    d = st.config.delivery
    on = {
        "email": d.email.enabled,
        "slack": d.slack.enabled,
        "discord": d.discord.enabled,
        "telegram": d.telegram.enabled,
    }
    return [c for c, enabled in on.items() if enabled]


def send_one(st: Settings, channel: str, payload: dict) -> None:
    d = st.config.delivery
    if channel == "email":
        send_email(d.email, payload["subject"], payload["text"], payload.get("html"))
    elif channel == "slack":
        _post(get(d.slack.url_env) or _missing(d.slack.url_env), {"text": _slack_text(payload["chat"])})
    elif channel == "discord":
        url = get(d.discord.url_env) or _missing(d.discord.url_env)
        for part in _chunks(payload["chat"], 1900):
            _post(url, {"content": part, "allowed_mentions": {"parse": []}})
    elif channel == "telegram":
        token, chat = get(d.telegram.token_env), get(d.telegram.chat_id_env)
        if not (token and chat):
            _missing(f"{d.telegram.token_env} and {d.telegram.chat_id_env}")
        for part in _chunks(payload["chat"], 3900):
            _post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                {"chat_id": chat, "text": part, "disable_web_page_preview": True},
            )
    else:
        raise DeliveryError(f"unknown channel {channel}")


def send_all(st: Settings, payload: dict, todo: list[str], on_done=None) -> tuple[list[str], list[str]]:
    """Each channel on its own: one failure never stops the others. Returns (done, errors)."""
    done, errors = [], []
    for channel in todo:
        try:
            send_one(st, channel, payload)
        except Exception as exc:
            errors.append(f"{channel}: {scrub(str(exc))}")
            continue
        done.append(channel)
        if on_done:
            on_done(channel)
    return done, errors


def send_chat(st: Settings, body: str) -> tuple[list[str], list[str]]:
    return send_all(st, {"chat": body}, [c for c in channels(st) if c in CHAT])


def _free(folder: Path, stem: str, suffix: str, stamp: str, sep: str = " ") -> Path:
    """`stem.suffix`, or `stem<sep>stamp.suffix` when an earlier run of the day already wrote that name."""
    path = folder / f"{stem}{suffix}"
    if not path.exists():
        return path
    path, n = folder / f"{stem}{sep}{stamp}{suffix}", 2
    while path.exists():
        path, n = folder / f"{stem}{sep}{stamp}{sep}{n}{suffix}", n + 1
    return path


def write_markdown(st: Settings, ctx: dict) -> Path:
    folder = st.out_path(st.config.delivery.markdown.folder)
    path, n = folder / f"{ctx['day']} {ctx['title']}.md", 2
    while path.exists():
        path, n = folder / f"{ctx['day']} {ctx['title']} ({n}).md", n + 1
    path.write_text(render.markdown(ctx), encoding="utf-8")
    return path


def write_site(st: Settings, ctx: dict) -> Path:
    cfg = st.config.delivery.site
    folder = st.out_path(cfg.folder)
    page = _free(folder, ctx["day"], ".html", ctx["stamp"], sep="-")  # site pages are URLs: no spaces
    html = render.site_html(ctx)
    page.write_text(html, encoding="utf-8")
    (folder / "index.html").write_text(html, encoding="utf-8")
    index = folder / "digests.json"
    items = json.loads(index.read_text(encoding="utf-8")) if index.exists() else []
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
    index.write_text(json.dumps(items, indent=1), encoding="utf-8")
    if cfg.rss:
        (folder / "feed.xml").write_text(render.rss(items, cfg.title, cfg.base_url), encoding="utf-8")
    return page


def write_local(st: Settings, ctx: dict, dry_run: bool = False) -> list[str]:
    """The HTML copy in paperbrief-data/out, then (not in a dry run) Markdown and the site. Returns what was written.

    A dry run writes only `<day> preview.html` (`<day> added preview.html` for added papers). ctx["added"] marks papers from `paperbrief add`: they get their own
    file and stay off the daily site.
    """
    d = st.config.delivery
    ctx.setdefault("stamp", f"{datetime.now():%H%M}")
    added = ctx.get("added", False)
    out, stem = st.dir("out"), f"{ctx['day']}{' added' if added else ''}"
    page = out / f"{stem} preview.html" if dry_run else _free(out, stem, ".html", ctx["stamp"])
    page.write_text(render.email_html(ctx), encoding="utf-8")
    done = [f"html:{page}"]
    if dry_run:
        # A preview never touches the Markdown folder (often a notes vault) or a served site.
        return done
    if d.markdown.enabled:
        done.append(f"markdown:{write_markdown(st, ctx)}")
    if d.site.enabled and not added:
        done.append(f"site:{write_site(st, ctx)}")
    return done


def payload(ctx: dict) -> dict:
    return {
        "subject": f"{ctx['title']}: {ctx['count']} papers · {datetime.now():%a %d %b}",
        "text": render.text(ctx),
        "html": render.email_html(ctx),
        "chat": render.chat(ctx),
    }


def publish(st: Settings, store: Store, ctx: dict, papers: list[Paper]) -> tuple[list[str], list[str]]:
    """Write the local copies, save the digest to the outbox (its papers become seen), then send each channel.

    A channel that fails stays in the outbox; the next run sends it again, and only it. Returns (done, errors).
    """
    done = write_local(st, ctx)
    data, todo = payload(ctx), channels(st)
    box = store.outbox_add(data, todo, papers)
    sent, errors = send_all(st, data, todo, on_done=lambda ch: store.outbox_done(box, ch))
    if errors:
        store.outbox_failed(box, "; ".join(errors))
    return done + sent, errors


def retry_outbox(st: Settings, store: Store) -> tuple[list[str], list[str]]:
    """Send what earlier runs could not. Channels that were turned off since are dropped."""
    done, errors = [], []
    pending, dropped = store.outbox()
    for box in dropped:
        log.error("digest %s was not delivered within %d days; it was dropped", box, OUTBOX_DAYS)
    enabled = set(channels(st))
    for box, data, todo in pending:
        for ch in [c for c in todo if c not in enabled]:
            store.outbox_done(box, ch)
        sent, errs = send_all(
            st, data, [c for c in todo if c in enabled], on_done=lambda ch, b=box: store.outbox_done(b, ch)
        )
        done += [f"{ch} (digest {box})" for ch in sent]
        errors += errs
        if errs:
            store.outbox_failed(box, "; ".join(errs))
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
            log.error("failure email not sent: %s", scrub(str(exc)))
    _, errors = send_chat(st, f"{title}\n{body[:1500]}")
    for e in errors:
        log.error("failure notice not sent: %s", e)
