"""The whole user configuration, validated. Every field has a default except what a user must choose."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Effort = Literal["low", "medium", "high"]
Provider = Literal["litellm", "claude-cli", "codex-cli", "mock", "none"]
Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
ALL_DAYS: list[Day] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Profile(Strict):
    description: str = ""
    description_file: str | None = None
    reader_level: Literal["student", "researcher", "clinician", "general"] = "researcher"
    language: str = "English"


class KeywordTopic(Strict):
    weight: float = 1.0
    terms: list[str] = Field(default_factory=list)


class Interests(Strict):
    keywords: dict[str, KeywordTopic] = Field(default_factory=dict)
    authors: list[str] = Field(default_factory=list)
    author_boost: float = 4.0
    exclude: list[str] = Field(default_factory=list)
    exclude_penalty: float = 4.0
    title_weight: float = 2.0
    min_keyword_score: float = 2.0
    max_candidates: int = 300


class Feed(Strict):
    name: str
    type: Literal["rss", "arxiv", "rxiv", "huggingface", "openalex", "crossref", "pubmed"]
    url: str | None = None
    filter: bool | None = None
    skip_url_contains: list[str] = Field(default_factory=list)
    server: Literal["biorxiv", "medrxiv"] | None = None
    categories: list[str] = Field(default_factory=list)
    issn: str | None = None
    prefix: str | None = None
    query: str | None = None
    filters: list[str] = Field(default_factory=list)
    min_upvotes: int = 0
    top: int = 20
    overlap_days: int = 1
    max_items: int = Field(default=1000, ge=1)
    venue: str | None = None
    enabled: bool = True

    @field_validator("url")
    @classmethod
    def _http(cls, v: str | None) -> str | None:
        if v is not None and not v.lower().startswith(("https://", "http://")):
            raise ValueError(f"feed url '{v}' must start with https:// or http://")
        return v


class Sources(Strict):
    packs: list[str] = Field(default_factory=list)
    feeds: list[Feed] = Field(default_factory=list)
    journals: list[str] = Field(default_factory=list)
    disable: list[str] = Field(default_factory=list)


class Selection(Strict):
    min_score: int = Field(default=8, ge=0, le=10)
    max_papers: int = Field(default=20, ge=0)
    top_picks: int = Field(default=5, ge=0)


class Stage(Strict):
    provider: Provider = "mock"
    model: str = "mock"
    effort: Effort = "medium"
    timeout: int = 600
    parallel: int = Field(default=4, ge=1, le=32)
    batch_size: int = Field(default=60, ge=1)
    fallback: list[str] = Field(default_factory=list)
    enabled: bool = True
    max_tokens: int | None = None


class Models(Strict):
    preset: str | None = None
    rank: Stage | None = None
    brief: Stage | None = None
    edit: Stage | None = None
    overview: Stage | None = None


class BriefStyle(Strict):
    length: Literal["short", "standard", "detailed"] = "standard"
    full_text: bool = True
    max_fulltext_chars: int = 60000
    sections: dict[str, bool] = Field(
        default_factory=lambda: {
            "plain_summary": True,
            "why_for_you": True,
            "why_in_general": True,
            "key_findings": True,
            "novelty": True,
            "how_they_did_it": True,
            "limits": True,
            "ideas_to_borrow": True,
        }
    )


class Budget(Strict):
    max_calls: int = 0
    max_tokens: int = 0
    max_usd: float = 0.0


class Schedule(Strict):
    days: list[Day] = Field(default_factory=lambda: list(ALL_DAYS))
    times: list[str] = Field(default_factory=lambda: ["07:00"])
    frequency: Literal["daily", "weekly"] = "daily"
    weekly_day: Day = "fri"
    catch_up: bool = True
    backend: Literal["auto", "launchd", "systemd", "cron", "windows", "github-actions"] = "auto"

    @field_validator("times")
    @classmethod
    def _hhmm(cls, v: list[str]) -> list[str]:
        for t in v:
            h, _, m = t.partition(":")
            if not (h.isdigit() and m.isdigit() and 0 <= int(h) < 24 and 0 <= int(m) < 60):
                raise ValueError(f"time '{t}' must be HH:MM (24-hour)")
        return v


class Email(Strict):
    enabled: bool = False
    method: Literal["smtp", "resend"] = "smtp"
    smtp_preset: Literal["gmail", "outlook", "custom"] = "gmail"
    host: str | None = None
    port: int | None = None
    username: str | None = None
    sender: str | None = None
    to: list[str] = Field(default_factory=list)
    password_env: str = "PAPERBRIEF_SMTP_PASSWORD"
    resend_key_env: str = "RESEND_API_KEY"


class Webhook(Strict):
    enabled: bool = False
    url_env: str = ""


class Slack(Webhook):
    url_env: str = "SLACK_WEBHOOK_URL"


class Discord(Webhook):
    url_env: str = "DISCORD_WEBHOOK_URL"


class Telegram(Strict):
    enabled: bool = False
    token_env: str = "TELEGRAM_BOT_TOKEN"
    chat_id_env: str = "TELEGRAM_CHAT_ID"


class MarkdownOut(Strict):
    enabled: bool = True
    folder: str = "digests"
    save_checkboxes: bool = True


class SiteOut(Strict):
    enabled: bool = False
    folder: str = "site"
    title: str = "PaperBrief"
    rss: bool = True
    base_url: str = ""


class Delivery(Strict):
    email: Email = Field(default_factory=Email)
    slack: Slack = Field(default_factory=Slack)
    discord: Discord = Field(default_factory=Discord)
    telegram: Telegram = Field(default_factory=Telegram)
    markdown: MarkdownOut = Field(default_factory=MarkdownOut)
    site: SiteOut = Field(default_factory=SiteOut)
    send_empty: bool = False
    notify_on_failure: bool = True


class Network(Strict):
    contact_email_env: str = "PAPERBRIEF_CONTACT_EMAIL"
    wait_minutes: int = 180
    timeout: int = 60


class Storage(Strict):
    data_dir: str | None = None
    trace_keep_days: int = 14
    trace_content: bool = False


class Config(Strict):
    version: Literal[1] = 1
    profile: Profile = Field(default_factory=Profile)
    interests: Interests = Field(default_factory=Interests)
    sources: Sources = Field(default_factory=Sources)
    selection: Selection = Field(default_factory=Selection)
    models: Models = Field(default_factory=Models)
    brief: BriefStyle = Field(default_factory=BriefStyle)
    budget: Budget = Field(default_factory=Budget)
    schedule: Schedule = Field(default_factory=Schedule)
    delivery: Delivery = Field(default_factory=Delivery)
    network: Network = Field(default_factory=Network)
    storage: Storage = Field(default_factory=Storage)
