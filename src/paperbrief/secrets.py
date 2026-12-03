"""Secrets come from the environment (or a .env file next to the config), then the OS keyring. Never from YAML."""

from __future__ import annotations

import logging
import os
import re

KEYRING_SERVICE = "paperbrief"
SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|WEBHOOK)", re.I)
QUERY = re.compile(r"(https?://[^\s?'\"<>]+)\?[^\s'\"<>]*")


_known: set[str] = set()  # every secret value `get` has returned, wherever it came from (env, .env, keyring)


def scrub(text: str) -> str:
    """Mask secret values (those `get` returned and those of secret-looking environment variables), then remove URL
    query strings (API keys travel there). Masking goes first: a secret webhook URL can hold its own query."""
    values = set(_known)
    values.update(v.strip() for n, v in os.environ.items() if SECRET_NAME.search(n))
    for value in sorted((v for v in values if len(v) > 6), key=len, reverse=True):
        text = text.replace(value, "***")
    return QUERY.sub(r"\1?[query removed]", text)


class ScrubFilter(logging.Filter):
    """Scrubs every log record, including tracebacks, before a handler writes it."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = scrub(record.getMessage()), None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        record.exc_info = None if record.exc_text else record.exc_info
        return True


def get(name: str) -> str:
    if not name:
        return ""
    value = os.environ.get(name, "").strip()
    if not value and not os.environ.get("PAPERBRIEF_NO_KEYRING"):
        try:
            import keyring

            value = (keyring.get_password(KEYRING_SERVICE, name) or "").strip()
        except Exception:
            value = ""
    if value:
        _known.add(value)
    return value


def where(name: str) -> str:
    """Where `get` finds the value: 'environment' (which includes .env), 'keyring', or ''."""
    if os.environ.get(name, "").strip():
        return "environment"
    if not os.environ.get("PAPERBRIEF_NO_KEYRING"):
        try:
            import keyring

            if keyring.get_password(KEYRING_SERVICE, name):
                return "keyring"
        except Exception:
            pass
    return ""


def delete(name: str) -> bool:
    if os.environ.get("PAPERBRIEF_NO_KEYRING"):
        return False
    try:
        import keyring

        keyring.delete_password(KEYRING_SERVICE, name)
        return True
    except Exception:
        return False


def put(name: str, value: str) -> bool:
    if os.environ.get("PAPERBRIEF_NO_KEYRING"):
        return False
    try:
        import keyring

        keyring.set_password(KEYRING_SERVICE, name, value)
        return True
    except Exception:
        return False


def redact(text: str, names: list[str]) -> str:
    for n in names:
        v = get(n)
        if v and len(v) > 4:
            text = text.replace(v, "***")
    return text
