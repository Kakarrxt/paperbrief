"""One digest run, start to finish, with every fail-safe."""

from __future__ import annotations

import logging
import shutil
import sys
import traceback
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from paperbrief import deliver, net, render, sources
from paperbrief.config.loader import Settings
from paperbrief.llm.core import AuthError, Ledger
from paperbrief.models import Paper
from paperbrief.pipeline import ai, fulltext, select
from paperbrief.secrets import ScrubFilter
from paperbrief.store import PENDING_DAYS, PENDING_TRIES, RunLock, Store

log = logging.getLogger("paperbrief")
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class FetchFailed(RuntimeError):
    """No feed answered: a network or config problem, reported without a traceback."""

    def __init__(self, message: str, errors: dict[str, str]):
        super().__init__(message)
        self.errors = errors


def open_store(st: Settings) -> Store:
    """The run state of this config. The first config to use a state folder is recorded as its owner."""
    # Outbox rows are owned by the config file name: it survives moving the folder, and keeps configs that
    # share a state folder (set explicitly) from sending or dropping each other's digests.
    store = Store(st.dir("state") / "seen.sqlite", st.path.name)
    if not store.get("owner"):
        store.set("owner", st.path.name)
    return store


class Detail(logging.Filter):
    """Keeps per-feed and progress lines (logged with extra=DETAIL) out of the console; the log file has them."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not getattr(record, "detail", False)


DETAIL = {"detail": True}
FIRST_RUN_DAYS = 7
MAX_CATCH_UP_DAYS = 30
last_html: Path | None = None


def setup_logging(st: Settings, verbose: bool = False) -> None:
    path = st.dir("logs") / f"{date.today().isoformat()}.log"
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    file, console = logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)
    file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    if not verbose:
        console.addFilter(Detail())
    for h in (file, console):
        h.addFilter(ScrubFilter())
        root.addHandler(h)
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("LiteLLM").setLevel(logging.WARNING)


def ledger_for(st: Settings) -> Ledger:
    root = st.dir("logs") / "trace"
    keep = st.config.storage.trace_keep_days
    cutoff = datetime.now().timestamp() - keep * 86400
    for old in root.glob("*"):
        if old.is_dir() and old.stat().st_mtime < cutoff:
            shutil.rmtree(old, ignore_errors=True)
    if keep <= 0:
        return Ledger(st.config.budget, None)
    trace = root / f"{datetime.now():%Y-%m-%d %H%M%S}"
    return Ledger(st.config.budget, trace, content=st.config.storage.trace_content)


def scheduled_today(st: Settings, today: date) -> bool:
    sch = st.config.schedule
    name = DAY_NAMES[today.weekday()]
    return name == sch.weekly_day if sch.frequency == "weekly" else name in sch.days


def _enrich(papers: list[Paper]) -> None:
    with net.client() as http:
        for p in papers:
            if len(p.abstract) < 300 and not p.arxiv_id and (p.doi or p.url):
                found = fulltext.landing_abstract(p, http)
                if len(found) > len(p.abstract):
                    p.abstract = found


def analyse(st: Settings, ledger: Ledger, selected: list[Paper]) -> tuple[dict, list[str]]:
    ai.brief_all(selected, st, ledger)
    notes = ai.edit_all(selected, st, ledger)
    return ai.overview(selected, st, ledger), notes


def windows(st: Settings, store: Store, today: date, since: date | None = None) -> dict[str, date]:
    """The start date of each feed's window: its last successful fetch (catch-up), else a default window."""
    if since is not None:
        return {f.name: since for f in st.feeds}
    sch = st.config.schedule
    default = today - timedelta(days=7 if sch.frequency == "weekly" else 2)
    first = today - timedelta(days=max(FIRST_RUN_DAYS, (today - default).days))
    floor = today - timedelta(days=MAX_CATCH_UP_DAYS)
    out = {}
    for f in st.feeds:
        last = store.feed_since(f.name)
        if not sch.catch_up:
            out[f.name] = default
        elif last is None:
            # A feed that never worked: from a week before it first failed, so an outage does not slide the window.
            failing = store.feed_failing_since(f.name)
            out[f.name] = max(min(first, failing - timedelta(days=FIRST_RUN_DAYS)) if failing else first, floor)
        else:
            out[f.name] = max(last, floor)
    return out


def run(st: Settings, dry_run: bool = False, force: bool = False, since: date | None = None) -> int:
    today = date.today()
    if not force and not scheduled_today(st, today):
        log.info("today (%s) is not a scheduled day (use --force to run anyway)", DAY_NAMES[today.weekday()])
        return 0 if dry_run else _drain(st)
    try:
        with RunLock(st.dir("state") / "run.lock"):
            return _run(st, dry_run, since, today)
    except RuntimeError as exc:
        if "another run holds" in str(exc):
            log.error(str(exc))
            return 4
        raise


def _drain(st: Settings) -> int:
    """On a day off, still send digests waiting in the outbox (a weekly schedule would otherwise wait a week)."""
    if not open_store(st).has_outbox():
        return 0
    try:
        with RunLock(st.dir("state") / "run.lock"):
            if not net.wait_for_network(st.config.network.wait_minutes):
                return 3
            sent, errors = deliver.retry_outbox(st, open_store(st))
    except RuntimeError as exc:
        if "another run holds" in str(exc):
            log.error(str(exc))
            return 4
        raise
    if sent:
        log.info("sent an earlier digest: %s", ", ".join(sent))
    if errors:
        log.error("still not delivered: %s", "; ".join(errors))
        deliver.notify_failure(st, "PaperBrief could not deliver", "\n".join(errors))
        return 1
    return 0


def _feed_notes(store: Store, errors: dict[str, str]) -> list[str]:
    notes = []
    for name, err in errors.items():
        streak, since = store.feed_streak(name)
        if streak + 1 >= 3:
            notes.append(
                f"feed {name} has failed {streak + 1} runs in a row (since {since}): {err}; "
                "check it with `paperbrief doctor --feeds`"
            )
        else:
            notes.append(f"feed failed: {name}: {err}")
    return notes


def _run(st: Settings, dry_run: bool, since: date | None, today: date) -> int:
    global last_html
    last_html = None
    net.set_contact_env(st.config.network.contact_email_env)
    if not net.wait_for_network(st.config.network.wait_minutes):
        log.error("no network; giving up until the next run")
        return 3
    store = open_store(st)
    failed_delivery: list[str] = []
    if not dry_run:
        resent, old_errors = deliver.retry_outbox(st, store)
        if resent:
            log.info("sent an earlier digest: %s", ", ".join(resent))
        failed_delivery += old_errors
    starts = windows(st, store, today, since)
    ledger = ledger_for(st)
    if ledger.trace_dir:
        log.info("trace of every AI call: %s", ledger.trace_dir, extra=DETAIL)
    stage = "fetch"
    outage = ""
    new: list[Paper] = []
    to_hold: list[Paper] = []
    try:
        held_back, expired = store.pending(peek=dry_run)
        if not st.feeds and not held_back:
            log.error("no sources: add packs, journals or feeds to %s (see docs/sources-and-packs.md)", st.path.name)
            return 1
        if expired and not dry_run:
            log.info("%d held papers were dropped after %d days or %d runs", expired, PENDING_DAYS, PENDING_TRIES)
        raw, errors, capped = sources.fetch_all(st.feeds, starts, st.config.network.timeout)
        if st.feeds and len(errors) == len(st.feeds):
            if not held_back:
                raise FetchFailed("every feed failed: " + "; ".join(f"{k}: {v}" for k, v in errors.items()), errors)
            log.error("every feed failed; going on with %d papers held from earlier runs", len(held_back))
            outage = "every feed failed: " + "; ".join(f"{k}: {v}" for k, v in errors.items())
        new = [p for p in select.dedupe(raw + held_back) if not store.is_seen(p)]
        if held_back and not dry_run:
            store.mark_seen([p for p in held_back if store.is_seen(p)])  # clears pending rows seen another way
        stage = "prefilter"
        candidates, overflow = select.split(new, st.config.interests)
        log.info(
            "fetched %d (+%d held from earlier runs), new %d, candidates %d",
            len(raw),
            len(held_back),
            len(new),
            len(candidates),
        )
        # Overflow that matched a keyword or author is held for the next run. Overflow with no match
        # (unfiltered feeds) is dropped, or a feed that always lists the same papers would return them forever.
        held = {id(p) for p in overflow if p.matched}
        to_hold = candidates + [p for p in overflow if p.matched]
        later = "not kept (a preview keeps nothing)" if dry_run else "held for the next run"
        if overflow:
            log.info(
                "over interests.max_candidates: %d matching papers %s, %d unmatched papers skipped",
                len(held),
                later,
                len(overflow) - len(held),
            )
        stage = "abstracts"
        _enrich(candidates)
        stage = "score"
        selected = ai.rank(candidates, st, ledger) if candidates else []
        unscored = [p for p in candidates if p.score == ai.UNSCORED]
        if unscored:
            log.warning("%d candidates were not scored and are %s", len(unscored), later)
            held |= {id(p) for p in unscored}
        for p in selected:
            log.info("selected %2d/10 [%s] %s | %s", p.score, p.group, p.title[:90], p.reason, extra=DETAIL)
        if candidates:
            spread = Counter(p.score for p in candidates)
            log.info(
                "scores of all candidates: %s",
                ", ".join(f"{k}:{v}" for k, v in sorted(spread.items(), reverse=True)),
                extra=DETAIL,
            )
        stage = "brief"
        glance, notes = analyse(st, ledger, selected)
        notes = (
            _feed_notes(store, errors)
            + [f"feed {n} reached max_items; older items were skipped" for n in capped]
            + notes
        )
        if ledger.line():
            log.info("usage: %s", ledger.line())
            notes.append(f"AI usage: {ledger.line()}")
        stats = {"fetched": len(new), "candidates": len(candidates), "selected": len(selected)}
        stage = "deliver"
        if not dry_run:
            # Before sending, so a crash while sending loses no held paper and no feed progress. The selected
            # papers become seen with the outbox entry, in one transaction.
            chosen = {id(p) for p in selected}
            store.mark_seen([p for p in new if id(p) not in held and id(p) not in chosen])
            # Selected papers are held too until the outbox entry marks them seen, so a crash before that point
            # cannot lose a paper whose feed checkpoint has already moved.
            store.hold([p for p in new if id(p) in held])
            store.hold([p for p in new if id(p) in chosen], count=False)
            store.record_feeds([f.name for f in st.feeds if f.name not in errors], errors, [f.name for f in st.feeds])
            to_hold = list(selected)
        if not selected and not st.config.delivery.send_empty:
            if not raw and not held_back:
                log.info("the feeds listed no papers in the windows from %s; nothing sent", min(starts.values()))
            elif not new:
                log.info("no new papers: every fetched paper was already seen; nothing sent")
            elif not candidates:
                log.info("no new paper matched your keywords or authors; nothing sent")
            else:
                log.info("no paper reached selection.min_score (%d); nothing sent", st.config.selection.min_score)
        else:
            ctx = render.context(
                selected,
                "PaperBrief",
                stats,
                notes,
                st.config.selection.top_picks,
                glance,
                save_boxes=st.config.delivery.markdown.save_checkboxes,
            )
            if dry_run:
                done = deliver.write_local(st, ctx, dry_run=True)
            else:
                done, errs = deliver.publish(st, store, ctx, selected)
                failed_delivery += errs
            last_html = Path(done[0].split(":", 1)[1])
            log.info("delivered: %s", ", ".join(done))
        if outage and not dry_run:
            deliver.notify_failure(st, "PaperBrief could not fetch any feed", outage)
        if failed_delivery:
            log.error("not delivered: %s; the next run sends it again", "; ".join(failed_delivery))
            deliver.notify_failure(st, "PaperBrief could not deliver", "\n".join(failed_delivery))
            return 1
        if outage:
            return 1
        if not dry_run:
            store.set("last_success", today.isoformat())
        log.info("done: %d papers", len(selected))
        return 0
    except FetchFailed as exc:
        log.error("%s (check the network, or run `paperbrief doctor --feeds`)", exc)
        if not dry_run:
            store.record_feeds([], exc.errors, [f.name for f in st.feeds])
            deliver.notify_failure(st, "PaperBrief could not fetch any feed", str(exc))
        return 1
    except AuthError as exc:
        log.error("%s", exc)
        if not dry_run:
            store.hold(to_hold)
            deliver.notify_failure(st, f"PaperBrief stopped at {stage}", str(exc))
        return 2
    except Exception as exc:
        log.exception("failed at %s", stage)
        if not dry_run:
            store.hold(to_hold)
            deliver.notify_failure(
                st,
                f"PaperBrief failed at {stage}",
                f"{type(exc).__name__}: {exc}\n\n" + "".join(traceback.format_exception(exc))[-2500:],
            )
        return 1
