"""Delivery channels, HTTP retries, pagination, URL safety, traces and the Windows lock path."""

import json
import smtplib
import ssl
from datetime import date

import httpx
import pytest

from paperbrief import deliver, net, store
from paperbrief.config.schema import Email, Feed
from paperbrief.llm.core import Ledger
from paperbrief.models import Paper, web_url
from paperbrief.sources import apis
from tests.conftest import write_config


class FakeSMTP:
    instances: list = []

    def __init__(self, host, port, timeout=60, context=None):
        self.host, self.port, self.context, self.calls = host, port, context, []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        self.calls.append(("starttls", context))

    def login(self, user, password):
        self.calls.append(("login", user))

    def send_message(self, msg):
        self.calls.append(("send", msg["To"]))


def email_cfg(**kw):
    return Email(enabled=True, sender="me@example.com", to=["you@example.com"], **kw)


def test_smtp_ssl_and_starttls_verify_certificates(monkeypatch):
    FakeSMTP.instances = []
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("PAPERBRIEF_SMTP_PASSWORD", "pw")
    deliver.send_email(email_cfg(), "s", "text", "<p>html</p>")
    deliver.send_email(email_cfg(smtp_preset="outlook"), "s", "text")
    ssl_conn, tls_conn = FakeSMTP.instances
    assert ssl_conn.port == 465 and isinstance(ssl_conn.context, ssl.SSLContext)
    assert tls_conn.calls[0][0] == "starttls" and isinstance(tls_conn.calls[0][1], ssl.SSLContext)
    assert ("send", "you@example.com") in tls_conn.calls


def test_smtp_login_failure_and_missing_secret(monkeypatch):
    class Refuses(FakeSMTP):
        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, b"no")

    monkeypatch.setattr(smtplib, "SMTP_SSL", Refuses)
    with pytest.raises(deliver.DeliveryError, match="PAPERBRIEF_SMTP_PASSWORD"):
        deliver.send_email(email_cfg(), "s", "t")
    monkeypatch.setenv("PAPERBRIEF_SMTP_PASSWORD", "pw")
    with pytest.raises(deliver.DeliveryError, match="login failed"):
        deliver.send_email(email_cfg(), "s", "t")


def test_smtp_retries_then_gives_up(monkeypatch):
    tries = []

    class Down(FakeSMTP):
        def __init__(self, *a, **k):
            tries.append(1)
            raise OSError("connection refused")

    monkeypatch.setattr(smtplib, "SMTP_SSL", Down)
    monkeypatch.setenv("PAPERBRIEF_SMTP_PASSWORD", "pw")
    with pytest.raises(OSError):
        deliver.send_email(email_cfg(), "s", "t")
    assert len(tries) == 5


def chat_settings(tmp_path, monkeypatch):
    from paperbrief.config import loader

    st = loader.load(str(write_config(tmp_path)))
    d = st.config.delivery
    d.slack.enabled = d.discord.enabled = d.telegram.enabled = True
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example.test/s")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example.test/d")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    return st


def test_chat_channels_are_isolated_and_safe(tmp_path, monkeypatch):
    st = chat_settings(tmp_path, monkeypatch)
    sent = []

    def post(url, payload):
        if "hooks.example.test" in url:
            raise deliver.DeliveryError("slack down")
        sent.append((url, payload))

    monkeypatch.setattr(deliver, "_post", post)
    done, errors = deliver.send_chat(st, "New: <!channel> & @everyone " + "x" * 5000)
    assert done == ["discord", "telegram"] and errors == ["slack: slack down"]
    discord = [p for u, p in sent if "discord" in u]
    assert len(discord) == 3 and all(p["allowed_mentions"] == {"parse": []} for p in discord)
    assert all(len(p["content"]) <= 1900 for p in discord)
    assert any(u == "https://api.telegram.org/bot123:abc/sendMessage" for u, _ in sent)


def test_slack_text_is_escaped(tmp_path, monkeypatch):
    st = chat_settings(tmp_path, monkeypatch)
    st.config.delivery.discord.enabled = st.config.delivery.telegram.enabled = False
    sent = []
    monkeypatch.setattr(deliver, "_post", lambda url, payload: sent.append(payload))
    deliver.send_chat(st, "a <!channel> & b")
    assert sent == [{"text": "a &lt;!channel&gt; &amp; b"}]


def test_missing_chat_secret_is_reported(tmp_path, monkeypatch):
    st = chat_settings(tmp_path, monkeypatch)
    monkeypatch.delenv("TELEGRAM_CHAT_ID")
    monkeypatch.setattr(deliver, "_post", lambda url, payload: None)
    done, errors = deliver.send_chat(st, "hi")
    assert "telegram" not in done and "missing secret" in errors[0]


def test_retry_after_is_honoured_and_capped(monkeypatch):
    waits, answers = [], iter([429, 503, 200])
    monkeypatch.setattr(net.time, "sleep", waits.append)

    def handler(request):
        code = next(answers)
        return httpx.Response(code, headers={"retry-after": "7" if code == 429 else "999"}, text="x")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        assert net.get(http, "https://api.example.test/x").status_code == 200
    assert waits == [7.0, net.MAX_RETRY_AFTER]


def test_contact_email_comes_from_the_configured_variable(monkeypatch):
    monkeypatch.setenv("LAB_CONTACT", "lab@example.org")
    net.set_contact_env("LAB_CONTACT")
    try:
        assert net.contact() == "lab@example.org" and "mailto:lab@example.org" in net.user_agent()
    finally:
        net.set_contact_env("PAPERBRIEF_CONTACT_EMAIL")


def paged(pages):
    calls = []

    def handler(request):
        calls.append(request.url)
        return httpx.Response(200, json=pages[len(calls) - 1])

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_crossref_pages_until_the_cap():
    item = {"title": ["A paper title here"], "DOI": "10.1/x", "URL": "https://x.test"}
    pages = [{"message": {"items": [item] * 200, "next-cursor": f"c{i}"}} for i in range(5)]
    http, calls = paged(pages)
    out = apis.crossref(Feed(name="J", type="crossref", issn="1234-5678", max_items=450), http, date(2026, 11, 1))
    assert len(out) == 450 and len(calls) == 3
    assert "cursor=%2A" in str(calls[0]) and "cursor=c0" in str(calls[1])


def test_openalex_follows_next_cursor():
    work = {"title": "A work title here", "id": "https://openalex.org/W1"}
    pages = [
        {"results": [work] * 200, "meta": {"next_cursor": "n1"}},
        {"results": [work] * 3, "meta": {"next_cursor": None}},
    ]
    http, calls = paged(pages)
    out = apis.openalex(Feed(name="O", type="openalex", query="q"), http, date(2026, 11, 1))
    assert len(out) == 203 and len(calls) == 2


def test_pubmed_fetches_in_batches_and_identifies_itself(monkeypatch):
    monkeypatch.setenv("PAPERBRIEF_CONTACT_EMAIL", "me@example.org")
    ids = [str(i) for i in range(450)]
    seen = []

    def handler(request):
        seen.append(request.url)
        if "esearch" in str(request.url):
            return httpx.Response(200, json={"esearchresult": {"idlist": ids}})
        n = len(request.url.params["id"].split(","))
        arts = "".join(
            f"<PubmedArticle><ArticleTitle>T {i}</ArticleTitle><PMID>{i}</PMID></PubmedArticle>" for i in range(n)
        )
        return httpx.Response(200, text=f"<PubmedArticleSet>{arts}</PubmedArticleSet>")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        out = apis.pubmed(Feed(name="P", type="pubmed", query="q"), http, date(2026, 11, 1))
    assert len(out) == 450 and len(seen) == 4
    assert all(u.params["tool"] == "paperbrief" and u.params["email"] == "me@example.org" for u in seen)


def test_feed_urls_and_links_must_be_web_urls():
    with pytest.raises(ValueError, match="must start with https://"):
        Feed(name="x", type="rss", url="file:///etc/passwd")
    assert web_url("javascript:alert(1)") == "" and web_url("https://a.test") == "https://a.test"
    p = Paper(title="t", url="javascript:alert(1)", source="s", venue="v", pdf_url="data:x")
    assert p.link == "" and p.pdf_link == ""


def test_traces_hold_metadata_unless_asked(tmp_path):
    from paperbrief.config.schema import Stage

    for content in (False, True):
        folder = tmp_path / str(content)
        Ledger(None, folder, content=content).trace("rank", Stage(), "SYSTEM", "PROFILE TEXT", {"a": 1}, "", 1.0, 5)
        record = json.loads(next(folder.glob("*.json")).read_text(encoding="utf-8"))
        assert ("user_prompt" in record) is content and record["tokens"] == 5


def test_windows_lock_check_never_signals(monkeypatch):
    monkeypatch.setattr(store.sys, "platform", "win32")
    monkeypatch.setattr(store.os, "kill", lambda *a: pytest.fail("os.kill must not run on Windows"))
    monkeypatch.setattr(store, "_alive_windows", lambda pid: True)
    assert store._runs_paperbrief(1234) is None
    monkeypatch.setattr(store, "_alive_windows", lambda pid: False)
    assert store._runs_paperbrief(1234) is False
