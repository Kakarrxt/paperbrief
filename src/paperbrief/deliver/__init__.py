"""Write and send a rendered digest. Each channel is sent on its own; a failed one is retried from the outbox."""

from __future__ import annotations

import hashlib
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


class Refused(DeliveryError):
    """The mail server accepted the message for some recipients and refused these."""

    def __init__(self, addresses: list[str]):
        super().__init__(f"the mail server refused {', '.join(addresses)}")
        self.addresses = addresses


def _smtp(cfg: Email, subject: str, text: str, html: str | None, to: list[str] | None = None) -> None:
    host, port = (cfg.host, cfg.port) if cfg.smtp_preset == "custom" else SMTP_PRESETS[cfg.smtp_preset]
    host, port = cfg.host or host, cfg.port or port
    if not host or not port:
        raise DeliveryError("delivery.email: set host and port for smtp_preset 'custom'")
    user = cfg.username or cfg.sender
    password = get(cfg.password_env)
    rcpt = to or cfg.to
    if not (user and password and rcpt):
        raise DeliveryError(f"delivery.email needs sender/username, to, and the secret {cfg.password_env}")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, f"PaperBrief <{cfg.sender or user}>", ", ".join(rcpt)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    for attempt in range(5):
        try:
            if port == 465:
                with smtplib.SMTP_SSL(host, port, timeout=60, context=ssl.create_default_context()) as s:
                    s.login(user, password)
                    refused = s.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=60) as s:
                    s.starttls(context=ssl.create_default_context())
                    s.login(user, password)
                    refused = s.send_message(msg)
            if refused:
                # The server took the message for the others; only these addresses still need it.
                raise Refused(sorted(refused))
            return
        except Refused:
            raise
        except smtplib.SMTPRecipientsRefused as exc:
            raise Refused(sorted(exc.recipients)) from None
        except smtplib.SMTPAuthenticationError:
            raise DeliveryError("email login failed: check the username and app password") from None
        except (OSError, smtplib.SMTPException):
            if attempt == 4:
                raise
            time.sleep(60)


def _resend(cfg: Email, subject: str, text: str, html: str | None, to: list[str] | None = None) -> None:
    key = get(cfg.resend_key_env)
    if not (key and cfg.sender and (to or cfg.to)):
        raise DeliveryError(f"delivery.email (resend) needs sender, to, and the secret {cfg.resend_key_env}")
    r = httpx.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {key}"},
        timeout=60,
        json={
            "from": f"PaperBrief <{cfg.sender}>",
            "to": to or cfg.to,
            "subject": subject,
            "text": text,
            "html": html or text,
        },
    )
    if r.status_code >= 300:
        raise DeliveryError(f"Resend answered {r.status_code}: {r.text[:200]}")


def send_email(cfg: Email, subject: str, text: str, html: str | None = None, to: list[str] | None = None) -> None:
    if cfg.method == "resend":
        _resend(cfg, subject, text, html, to)
    else:
        _smtp(cfg, subject, text, html, to)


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


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


def _address(a: str) -> str:
    local, _, domain = a.strip().rpartition("@")
    return f"{local}@{domain.lower()}" if local else a.strip()


def target(st: Settings, channel: str) -> dict | None:
    """Where a channel sends right now, resolved once per attempt: {"fp": fingerprint, ...what sending needs}.

    None when a secret it needs is not available (a locked keyring, a missing variable). The fingerprint holds no
    secret: webhook URLs and bot tokens are hashed.
    """
    d = st.config.delivery
    if channel == "email":
        e = d.email
        host, port = (e.host, e.port) if e.smtp_preset == "custom" else SMTP_PRESETS[e.smtp_preset]
        rcpt = sorted(_address(a) for a in e.to)
        return {"fp": _digest("email", e.method, str(e.host or host), str(e.port or port), e.sender or "", *rcpt)}
    if channel in ("slack", "discord"):
        url = get((d.slack if channel == "slack" else d.discord).url_env)
        return {"fp": _digest(channel, url), "url": url} if url else None
    if channel == "telegram":
        token, chat = get(d.telegram.token_env), get(d.telegram.chat_id_env)
        if not (token and chat):
            return None
        return {
            "fp": _digest("telegram", token, chat),
            "url": f"https://api.telegram.org/bot{token}/sendMessage",
            "chat": chat,
        }
    return None


def _secret_names(st: Settings, channel: str) -> str:
    d = st.config.delivery
    return {
        "slack": d.slack.url_env,
        "discord": d.discord.url_env,
        "telegram": f"{d.telegram.token_env} and {d.telegram.chat_id_env}",
    }.get(channel, channel)


def destination(st: Settings, channel: str) -> str:
    """The fingerprint of where a channel sends now; empty when a secret it needs is missing."""
    t = target(st, channel)
    return t["fp"] if t else ""


def send_one(st: Settings, channel: str, payload: dict, to: dict | None, done_parts: int = 0, on_part=None) -> None:
    """Send one channel to `to`, the target the caller resolved once (None: a secret is missing).
    Split chat messages skip the first done_parts parts."""
    d = st.config.delivery
    if channel == "email":
        send_email(d.email, payload["subject"], payload["text"], payload.get("html"), payload.get("email_to"))
        return
    if to is None:
        _missing(_secret_names(st, channel))
        return
    if channel == "slack":
        _post(to["url"], {"text": _slack_text(payload["chat"])})
        return
    parts: list[dict]
    if channel == "discord":
        parts = [{"content": part, "allowed_mentions": {"parse": []}} for part in _chunks(payload["chat"], 1900)]
    elif channel == "telegram":
        parts = [
            {"chat_id": to["chat"], "text": part, "disable_web_page_preview": True}
            for part in _chunks(payload["chat"], 3900)
        ]
    else:
        raise DeliveryError(f"unknown channel {channel}")
    for i, body in enumerate(parts):
        if i < done_parts:
            continue
        _post(to["url"], body)
        if on_part:
            on_part(i + 1)


def send_all(
    st: Settings,
    payload: dict,
    todo: list[str],
    on_done=None,
    parts: dict | None = None,
    on_part=None,
    on_refused=None,
    targets: dict | None = None,
) -> tuple[list[str], list[str]]:
    """Each channel on its own: one failure never stops the others. Returns (done, errors)."""
    done, errors = [], []
    parts = parts or {}
    targets = targets or {}
    for channel in todo:
        try:
            send_one(
                st,
                channel,
                payload,
                targets[channel] if channel in targets else target(st, channel),
                parts.get(channel, 0),
                (lambda n, ch=channel: on_part(ch, n)) if on_part else None,
            )
        except Refused as exc:
            if on_refused:
                on_refused(exc.addresses)
            errors.append(f"{channel}: {scrub(str(exc))}")
            continue
        except Exception as exc:
            errors.append(f"{channel}: {scrub(str(exc))}")
            continue
        done.append(channel)
        if on_done:
            on_done(channel)
    return done, errors


def send_chat(st: Settings, body: str) -> tuple[list[str], list[str]]:
    """A short notice to the chat channels (failure notices): no outbox, no retry."""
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


def _send_queued(
    st: Settings, store: Store, box: str, data: dict, todo: list[str], parts: dict, targets: dict
) -> tuple[list[str], list[str]]:
    def refused(addresses: list[str]) -> None:
        store.outbox_payload(box, {**data, "email_to": addresses})

    return send_all(
        st,
        data,
        todo,
        on_done=lambda ch: store.outbox_done(box, ch),
        parts=parts,
        on_part=lambda ch, n: store.outbox_part(box, ch, n),
        on_refused=refused,
        targets=targets,
    )


def publish(st: Settings, store: Store, ctx: dict, papers: list[Paper]) -> tuple[list[str], list[str]]:
    """Write the local copies, save the digest to the outbox (its papers become seen), then send each channel.

    A channel that fails stays in the outbox; later runs send it again, and only it. Delivery is at least once:
    a crash after a provider accepted a message but before that was recorded can repeat it. Returns (done, errors).
    """
    done = write_local(st, ctx)
    data, todo = payload(ctx), channels(st)
    targets = {ch: target(st, ch) for ch in todo}
    box = store.outbox_add(data, {ch: (t["fp"] if t else "") for ch, t in targets.items()}, papers)
    if box is None:
        return done, []
    sent, errors = _send_queued(st, store, box, data, todo, {}, targets)
    if errors:
        store.outbox_failed(box, "; ".join(errors))
    return done + sent, errors


def retry_outbox(st: Settings, store: Store) -> tuple[list[str], list[str]]:
    """Send what earlier runs could not.

    A channel turned off since, or now pointing somewhere else, is dropped. A channel whose secret is missing right
    now is kept for the next run. A digest dropped after OUTBOX_DAYS is saved in paperbrief-data/out.
    """
    done, errors = [], []
    pending, expired = store.outbox()
    for q in expired:
        page = st.dir("out") / f"{q.id} undelivered.html"
        try:
            page.write_text(
                q.payload.get("html") or q.payload.get("text") or q.payload.get("chat", ""), encoding="utf-8"
            )
        except OSError as exc:
            errors.append(f"an expired digest could not be saved ({exc}); it stays queued")
            continue
        store.outbox_drop(q.id)
        msg = f"a digest could not be sent to {', '.join(q.todo)} for {OUTBOX_DAYS} days; it is saved as {page}"
        log.error(msg)
        errors.append(msg)
    enabled = set(channels(st))
    for q in pending:
        go, targets = [], {}
        for ch in q.todo:
            now = target(st, ch)
            before = q.dest.get(ch, "")
            if ch not in enabled:
                log.warning("digest %s: %s is turned off; not sending it there", q.id, ch)
            elif now is None:
                errors.append(f"{ch}: missing secret {_secret_names(st, ch)}; the digest waits for the next run")
                continue
            elif before and before != now["fp"]:
                log.warning("digest %s: %s now goes somewhere else; the old digest is not sent there", q.id, ch)
            else:
                if not before:
                    store.outbox_dest(q.id, ch, now["fp"])  # bind it now, so later parts cannot go elsewhere
                go.append(ch)
                targets[ch] = now
                continue
            store.outbox_done(q.id, ch)
        sent, errs = _send_queued(st, store, q.id, q.payload, go, q.parts, targets)
        done += [f"{ch} (digest {q.id})" for ch in sent]
        errors += errs
        if errs:
            store.outbox_failed(q.id, "; ".join(errs))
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
