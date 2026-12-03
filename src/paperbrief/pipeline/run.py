"""One digest run, start to finish, with every fail-safe."""

from __future__ import annotations

import logging
import shutil
import sys
import traceback
from collections import Counter
from datetime import date, datetime, timedelta

from paperbrief import deliver, net, render, sources
from paperbrief.config.loader import Settings
from paperbrief.llm.core import AuthError, Ledger
from paperbrief.models import Paper
from paperbrief.pipeline import ai, fulltext, select
from paperbrief.secrets import ScrubFilter
from paperbrief.store import RunLock, Store

log = logging.getLogger("paperbrief")
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class FetchFailed(RuntimeError):
    """No feed answered: a network or config problem, reported without a traceback."""


def setup_logging(st: Settings, verbose: bool = False) -> None:
    path = st.dir("logs") / f"{date.today().isoformat()}.log"
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(path), logging.StreamHandler(sys.stdout)],
    )
    for h in logging.getLogger().handlers:
        h.addFilter(ScrubFilter())
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("LiteLLM").setLevel(logging.WARNING)


def ledger_for(st: Settings) -> Ledger:
    root = st.dir("logs") / "trace"
    cutoff = datetime.now().timestamp() - st.config.storage.trace_keep_days * 86400
    for old in root.glob("*"):
        if old.is_dir() and old.stat().st_mtime < cutoff:
            shutil.rmtree(old, ignore_errors=True)
    if st.config.storage.trace_keep_days <= 0:
        return Ledger(st.config.budget, None)
    return Ledger(st.config.budget, root / f"{datetime.now():%Y-%m-%d %H%M%S}")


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


def run(st: Settings, dry_run: bool = False, force: bool = False, since: date | None = None) -> int:
    today = date.today()
    if not force and not scheduled_today(st, today):
        log.info(
            "today (%s) is not a scheduled day; nothing to do (use --force to run anyway)", DAY_NAMES[today.weekday()]
        )
        return 0
    try:
        with RunLock(st.dir("state") / "run.lock"):
            return _run(st, dry_run, since, today)
    except RuntimeError as exc:
        if "another run holds" in str(exc):
            log.error(str(exc))
            return 4
        raise


def _run(st: Settings, dry_run: bool, since: date | None, today: date) -> int:
    if not net.wait_for_network(st.config.network.wait_minutes):
        log.error("no network; giving up until the next run")
        return 3
    store = Store(st.dir("state") / "seen.sqlite")
    last = store.get("last_success")
    if since is None:
        default = today - timedelta(days=7 if st.config.schedule.frequency == "weekly" else 2)
        since = date.fromisoformat(last) if (last and st.config.schedule.catch_up) else default
    ledger = ledger_for(st)
    if ledger.trace_dir:
        log.info("trace of every AI call: %s", ledger.trace_dir)
    stage = "fetch"
    try:
        raw, errors = sources.fetch_all(st.feeds, since, st.config.network.timeout)
        if st.feeds and len(errors) == len(st.feeds):
            raise FetchFailed("every feed failed: " + "; ".join(errors))
        new = [p for p in select.dedupe(raw) if not store.is_seen(p)]
        stage = "prefilter"
        candidates, overflow = select.split(new, st.config.interests)
        log.info("fetched %d, new %d, candidates %d", len(raw), len(new), len(candidates))
        # Overflow that matched a keyword or author stays unseen for the next run. Overflow with no match
        # (unfiltered feeds) is dropped, or a feed that always lists the same papers would return them forever.
        held = {id(p) for p in overflow if p.matched}
        if overflow:
            log.info(
                "over interests.max_candidates: %d matching papers kept for the next run, %d unmatched papers skipped",
                len(held),
                len(overflow) - len(held),
            )
        stage = "abstracts"
        _enrich(candidates)
        stage = "score"
        selected = ai.rank(candidates, st, ledger) if candidates else []
        unscored = [p for p in candidates if p.score == ai.UNSCORED]
        if unscored:
            log.warning("%d candidates were not scored; they stay unseen for the next run", len(unscored))
            held |= {id(p) for p in unscored}
        for p in selected:
            log.info("selected %2d/10 [%s] %s | %s", p.score, p.group, p.title[:90], p.reason)
        if candidates:
            spread = Counter(p.score for p in candidates)
            log.info(
                "scores of all candidates: %s", ", ".join(f"{k}:{v}" for k, v in sorted(spread.items(), reverse=True))
            )
        stage = "brief"
        glance, notes = analyse(st, ledger, selected)
        notes = [f"feed failed: {e}" for e in errors] + notes
        if ledger.line():
            log.info("usage: %s", ledger.line())
            notes.append(f"AI usage: {ledger.line()}")
        stats = {"fetched": len(new), "candidates": len(candidates), "selected": len(selected)}
        stage = "deliver"
        if not selected and not st.config.delivery.send_empty:
            if not raw:
                log.info("the feeds listed no papers in the window from %s; nothing sent", since.isoformat())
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
            done, failed = deliver.deliver(st, ctx, dry_run)
            log.info("delivered: %s", ", ".join(done))
            if failed:
                raise deliver.DeliveryError("; ".join(failed))
        if not dry_run:
            store.mark_seen([p for p in new if id(p) not in held])
            store.set("last_success", today.isoformat())
        log.info("done: %d papers", len(selected))
        return 0
    except FetchFailed as exc:
        log.error("%s (check the network, or run `paperbrief doctor --feeds`)", exc)
        if not dry_run:
            deliver.notify_failure(st, "PaperBrief could not fetch any feed", str(exc))
        return 1
    except AuthError as exc:
        log.error("%s", exc)
        if not dry_run:
            deliver.notify_failure(st, f"PaperBrief stopped at {stage}", str(exc))
        return 2
    except Exception as exc:
        log.exception("failed at %s", stage)
        if not dry_run:
            deliver.notify_failure(
                st,
                f"PaperBrief failed at {stage}",
                f"{type(exc).__name__}: {exc}\n\n" + "".join(traceback.format_exception(exc))[-2500:],
            )
        return 1
