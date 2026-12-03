"""Secrets come from the environment (or a .env file next to the config), then the OS keyring. Never from YAML."""

from __future__ import annotations

import os

KEYRING_SERVICE = "paperbrief"


def get(name: str) -> str:
    if not name:
        return ""
    value = os.environ.get(name, "").strip()
    if value or os.environ.get("PAPERBRIEF_NO_KEYRING"):
        return value
    try:
        import keyring

        return (keyring.get_password(KEYRING_SERVICE, name) or "").strip()
    except Exception:
        return ""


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
