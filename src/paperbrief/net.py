"""HTTP with retries, per-host politeness and a wait for the network."""

from __future__ import annotations

import email.utils
import ipaddress
import logging
import math
import os
import socket
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import httpx

from paperbrief import __version__

log = logging.getLogger(__name__)

# Hosts whose terms ask for spaced, one-at-a-time requests (arXiv: one every 3 s, single connection).
POLITE_HOSTS = {
    "arxiv.org": 3.0,
    "export.arxiv.org": 3.0,
    "rss.arxiv.org": 3.0,
    "eutils.ncbi.nlm.nih.gov": 0.4,  # 3 requests/s without an API key
    "api.crossref.org": 0.25,
    "api.openalex.org": 0.15,
    "api.biorxiv.org": 0.5,
    "api.unpaywall.org": 0.2,
}
MAX_RETRY_AFTER = 120.0
_locks: dict[str, threading.Lock] = {}
_last: dict[str, float] = {}
_guard = threading.Lock()


_contact_env = "PAPERBRIEF_CONTACT_EMAIL"


def set_contact_env(name: str) -> None:
    """Use network.contact_email_env from the config for the User-Agent and API contact parameters."""
    global _contact_env
    _contact_env = name or "PAPERBRIEF_CONTACT_EMAIL"


def contact() -> str:
    return os.environ.get(_contact_env, "").strip()


def user_agent() -> str:
    contact_addr = contact()
    base = f"paperbrief/{__version__} (+https://github.com/Kakarrxt/paperbrief)"
    return f"{base} mailto:{contact_addr}" if contact_addr else base


def client(timeout: int = 60) -> httpx.Client:
    return httpx.Client(headers={"User-Agent": user_agent()}, follow_redirects=True, timeout=timeout)


def _polite_slot(host: str):
    gap = next((g for h, g in POLITE_HOSTS.items() if host == h or host.endswith("." + h)), None)
    if gap is None:
        return None, 0.0
    with _guard:
        lock = _locks.setdefault(host, threading.Lock())
    return lock, gap


def _resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def get(http: httpx.Client, url: str, tries: int = 4, backoff: float = 20.0, **kw) -> httpx.Response:
    host = urlparse(url).hostname or ""
    lock, gap = _polite_slot(host)
    r: httpx.Response | None = None
    for attempt in range(tries):
        try:
            if lock:
                # Holding the lock during the request keeps one connection per host and enforces the gap.
                with lock:
                    wait = gap - (time.monotonic() - _last.get(host, 0.0))
                    if wait > 0:
                        time.sleep(wait)
                    try:
                        r = http.get(url, **kw)
                    finally:
                        _last[host] = time.monotonic()
            else:
                r = http.get(url, **kw)
            if r.status_code < 500 and r.status_code != 429:
                if kw.get("follow_redirects") is False and r.is_redirect:
                    return r
                return r.raise_for_status()
        except httpx.TransportError:
            # A host that does not resolve while the network is up is a dead feed, not a blip: fail now.
            if attempt == tries - 1 or not _resolves(host):
                raise
            r = None
        if attempt < tries - 1:
            wait = _retry_after(r)
            time.sleep(backoff * (attempt + 1) if wait is None else wait)
    if r is None:
        raise httpx.TransportError(f"no response from {host}")
    return r.raise_for_status()


def _retry_after(r: httpx.Response | None) -> float | None:
    """Seconds a Retry-After header asks for (a number or an HTTP date), capped; None when there is none."""
    raw = (r.headers.get("retry-after", "") if r is not None else "").strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)  # the old asctime form carries no zone; HTTP dates are GMT
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    if not math.isfinite(seconds):
        return None
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)


class NotPublic(httpx.HTTPError):
    """A URL from feed text points at this machine or a private network."""


def _ips(host: str) -> list[str]:
    try:
        return [str(info[4][0]) for info in socket.getaddrinfo(host, None)]
    except OSError:
        return []


def is_public(url: str) -> bool:
    """True if the URL is http(s) and its host resolves, only to public addresses. A host that does not resolve is
    refused (fail closed). The check and the connection resolve separately, so a DNS answer that changes in between
    (rebinding) is not caught; feeds rarely control the DNS of the pages they link to."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    host = parts.hostname.strip("[]")
    try:
        addrs = [host] if ipaddress.ip_address(host) else []
    except ValueError:
        addrs = _ips(host)
    return bool(addrs) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs)


def get_public(http: httpx.Client, url: str, tries: int = 1, hops: int = 5, **kw) -> httpx.Response:
    """GET a URL that came from feed or paper text. Each redirect is checked too, so a feed cannot point PaperBrief
    at a local service or a cloud metadata address."""
    for _ in range(hops + 1):
        if not is_public(url):
            raise NotPublic(f"refused a non-public or non-web address: {urlparse(url).hostname or url}")
        r = get(http, url, tries=tries, follow_redirects=False, **kw)
        if not r.is_redirect:
            return r
        url = urljoin(url, r.headers.get("location", ""))
    raise NotPublic(f"too many redirects from {urlparse(url).hostname}")


def wait_for_network(max_minutes: int, probe: str = "doi.org") -> bool:
    for minute in range(max_minutes + 1):
        try:
            socket.getaddrinfo(probe, 443)
            if minute:
                log.info("network back after %d min", minute)
            return True
        except OSError:
            if minute == 0:
                log.warning("no network; waiting up to %d min", max_minutes)
            if minute < max_minutes:
                time.sleep(60)
    return False
