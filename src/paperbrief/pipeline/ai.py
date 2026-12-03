"""AI stages: score, brief, edit and overview. Failures degrade gracefully and never stop a run."""

from __future__ import annotations

import json
import logging
import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from paperbrief import net
from paperbrief.config.loader import Settings
from paperbrief.llm.core import AuthError, BudgetExceeded, Ledger, ask
from paperbrief.models import Paper
from paperbrief.pipeline import fulltext

log = logging.getLogger(__name__)
DETAIL = {"detail": True}  # progress lines: log file only, unless -v
PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
UNSCORED = -1  # below every floor: a paper the AI never scored is never selected, and the run keeps it unseen
GROUPS = ["your-field", "methods-from-elsewhere", "adjacent-fields", "reviews-and-perspectives", "wildcard"]

FIELD_SPECS = {
    "one_line": ("string", "the main result in one sentence (at most 25 words)"),
    "plain_summary": (
        "string",
        "3-5 sentences a smart non-specialist can follow: the problem, what they did, what they found",
    ),
    "why_for_you": (
        "string",
        "2-3 sentences on why this matters to this reader's own work; say plainly if the link is weak",
    ),
    "why_in_general": ("string", "1-2 sentences on why the field cares"),
    "key_findings": ("array", "3-5 concrete findings, with numbers where possible"),
    "novelty": ("string", "what is new compared with earlier work, 1-3 sentences"),
    "how_they_did_it": ("string", "the method in 2-4 plain sentences (data, model or design, how it was tested)"),
    "limits": ("string", "main weaknesses or open questions, 1-3 sentences"),
    "ideas_to_borrow": (
        "string",
        "one concrete idea for how this reader could use or test this in their own work, 1-2 sentences; empty string if none",
    ),
}
LENGTH_HINT = {
    "short": "keep every field to its minimum length",
    "standard": "use the stated lengths",
    "detailed": "use the upper end of each length and add specific numbers",
}


def prompt_file(st: Settings, name: str) -> str:
    override = st.path.parent / "prompts" / name
    return (override if override.is_file() else PROMPTS / name).read_text(encoding="utf-8")


def _fill(text: str, st: Settings, **extra: str) -> str:
    cfg = st.config
    values = {
        "PROFILE": st.profile_text or "(no profile given)",
        "LEVEL": cfg.profile.reader_level,
        "LANGUAGE": cfg.profile.language,
        "LENGTH": LENGTH_HINT[cfg.brief.length],
        "GROUPS": ", ".join(f"`{g}`" for g in GROUPS),
        **extra,
    }
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", v)
    return text


def brief_schema(st: Settings) -> dict:
    fields = ["one_line"] + [k for k, on in st.config.brief.sections.items() if on and k in FIELD_SPECS]
    props: dict[str, Any] = {}
    for k in fields:
        kind, _ = FIELD_SPECS[k]
        props[k] = {"type": "array", "items": {"type": "string"}} if kind == "array" else {"type": "string"}
    props["read_advice"] = {"type": "string", "enum": ["skim", "read", "deep read"]}
    return {"type": "object", "properties": props, "required": list(props)}


RANK_SCHEMA = {
    "type": "object",
    "properties": {
        "papers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "score": {"type": "integer", "minimum": 0, "maximum": 10},
                    "group": {"type": "string", "enum": GROUPS},
                    "reason": {"type": "string"},
                },
                "required": ["id", "score", "group", "reason"],
            },
        }
    },
    "required": ["papers"],
}


def rank(papers: list[Paper], st: Settings, ledger: Ledger, floor: int | None = None) -> list[Paper]:
    stage = st.stages["rank"]
    system = _fill(prompt_file(st, "rank.md"), st)
    by_id = {f"p{i}": p for i, p in enumerate(papers)}
    ids = list(by_id)
    for p in papers:
        p.score = UNSCORED
    batches, failed, budget_stop = 0, 0, False
    for start in range(0, len(ids), stage.batch_size):
        batches += 1
        chunk = ids[start : start + stage.batch_size]
        items = [
            {"id": i, "title": by_id[i].title, "venue": by_id[i].venue, "abstract": by_id[i].abstract[:1500]}
            for i in chunk
        ]
        prompt = "Score these papers. Return one entry per id.\n\n" + json.dumps(items, ensure_ascii=False)
        label = f"rank papers {start + 1}-{start + len(chunk)}"
        try:
            try:
                answer = ask(stage, ledger, system, prompt, RANK_SCHEMA, label)
            except (AuthError, BudgetExceeded):
                raise
            except Exception as exc:
                log.warning("%s failed once (%s); retrying", label, exc)
                answer = ask(stage, ledger, system, prompt, RANK_SCHEMA, label)
        except BudgetExceeded as exc:
            log.warning("%s; unscored papers are skipped", exc)
            budget_stop = True
            break
        except AuthError:
            raise
        except Exception as exc:
            failed += 1
            log.warning("%s failed twice (%s); these %d papers stay unscored", label, exc, len(chunk))
            continue
        rows = answer.get("papers") if isinstance(answer, dict) else None
        for row in rows if isinstance(rows, list) else []:
            rid = row.get("id") if isinstance(row, dict) else None
            if not isinstance(rid, str) or rid not in chunk:
                continue
            hit = by_id[rid]
            score = row.get("score")
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
                continue  # no usable score: the paper stays unscored and is held for the next run
            hit.score = max(0, min(10, int(score)))
            group = row.get("group")
            hit.group = group if isinstance(group, str) and group in GROUPS else "wildcard"
            hit.reason = row.get("reason", "")
        log.info("scored %d/%d", min(start + stage.batch_size, len(ids)), len(ids), extra=DETAIL)
    if batches and failed == batches:
        raise RuntimeError(f"every scoring batch failed ({failed}); check the rank model with `paperbrief doctor`")
    if batches and not budget_stop and all(p.score == UNSCORED for p in papers):
        raise RuntimeError("no scoring answer gave a usable score; check the rank model with `paperbrief doctor`")
    cut = st.config.selection.min_score if floor is None else floor
    keep = sorted((p for p in papers if p.score >= cut), key=lambda p: (p.score, p.prefilter_score), reverse=True)
    cap = st.config.selection.max_papers
    return keep[:cap] if cap else keep


def _brief_prompt(p: Paper, text: str) -> str:
    head = {
        "title": p.title,
        "venue": p.venue,
        "date": p.date,
        "authors": p.authors[:12],
        "link": p.link,
        "why it was picked": p.reason,
        "text you have": p.read_level,
    }
    return f"Paper metadata:\n{json.dumps(head, ensure_ascii=False)}\n\nPaper text:\n{text}"


def brief_all(papers: list[Paper], st: Settings, ledger: Ledger) -> None:
    stage, style = st.stages["brief"], st.config.brief
    schema = brief_schema(st)
    fields = "\n".join(f"- `{k}`: {FIELD_SPECS[k][1]}." for k in schema["properties"] if k in FIELD_SPECS)
    system = _fill(prompt_file(st, "brief.md"), st, FIELDS=fields + "\n- `read_advice`: `skim`, `read` or `deep read`.")

    stop = threading.Event()

    def one(p: Paper, http) -> None:
        if stop.is_set():
            return
        text = fulltext.get_text(p, http, style.max_fulltext_chars) if style.full_text else p.abstract
        for attempt in (1, 2):
            if stop.is_set():
                return
            try:
                answer = ask(stage, ledger, system, _brief_prompt(p, text), schema, f"brief {p.title}")
                if not _brief_ok(answer, schema):
                    raise ValueError("the brief does not match its schema (missing fields or wrong types)")
                p.brief = answer
                return
            except (AuthError, BudgetExceeded):
                stop.set()
                raise
            except Exception as exc:
                log.warning("brief %d failed for %s: %s", attempt, p.title[:60], exc)
            if attempt == 1 and p.read_level == "full text":
                p.read_level, text = "abstract only", p.abstract
        p.brief = {}

    with net.client() as http, ThreadPoolExecutor(max_workers=stage.parallel) as pool:
        futures = [pool.submit(one, p, http) for p in papers]
        budget_note = False
        for i, f in enumerate(as_completed(futures), 1):
            try:
                f.result()
            except BudgetExceeded as exc:
                if not budget_note:
                    log.warning("%s; remaining papers keep their abstract", exc)
                    budget_note = True
            except AuthError:
                for other in futures:
                    other.cancel()
                raise
            log.info("briefed %d/%d", i, len(papers), extra=DETAIL)


def _brief_ok(brief, schema: dict) -> bool:
    """True if an edited brief has every required field with the right type (strings, or lists of strings)."""
    if not isinstance(brief, dict):
        return False
    for key in schema["required"]:
        kind = schema["properties"][key].get("type")
        value = brief.get(key)
        if kind == "array":
            if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
                return False
        elif not isinstance(value, str):
            return False
    return True


def edit_all(papers: list[Paper], st: Settings, ledger: Ledger) -> list[str]:
    stage = st.stages["edit"]
    notes: list[str] = []
    briefed = {f"p{i}": p for i, p in enumerate(papers) if p.brief}
    if not stage.enabled or stage.provider == "none" or not briefed:
        return notes
    system = _fill(prompt_file(st, "edit.md"), st)
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "papers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "group": {"type": "string", "enum": GROUPS},
                        "brief": brief_schema(st),
                    },
                    "required": ["id", "group", "brief"],
                },
            }
        },
        "required": ["papers"],
    }
    ids, edited = list(briefed), 0
    for start in range(0, len(ids), stage.batch_size):
        batch = {i: briefed[i] for i in ids[start : start + stage.batch_size]}
        items = [
            {
                "id": i,
                "title": p.title,
                "venue": p.venue,
                "score": p.score,
                "group": p.group,
                "read_level": p.read_level,
                "brief": p.brief,
            }
            for i, p in batch.items()
        ]
        try:
            answer = ask(
                stage,
                ledger,
                system,
                "Edit these briefs. Return one entry per id.\n\n" + json.dumps(items, ensure_ascii=False),
                schema,
                f"edit {len(batch)} briefs",
            )
        except AuthError:
            raise
        except Exception as exc:
            log.warning("edit batch failed: %s", exc)
            continue
        rows = answer.get("papers") if isinstance(answer, dict) else None
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            p, new, group = batch.get(str(row.get("id"))), row.get("brief"), row.get("group")
            if (
                p is not None
                and isinstance(new, dict)
                and _brief_ok(new, schema["properties"]["papers"]["items"]["properties"]["brief"])
            ):
                p.brief = new
                p.group = group if isinstance(group, str) and group in GROUPS else p.group
                edited += 1
    if edited < len(ids):
        notes.append(f"editor pass covered {edited} of {len(ids)} briefs")
    return notes


def overview(papers: list[Paper], st: Settings, ledger: Ledger) -> dict:
    stage = st.stages["overview"]
    briefed = {f"p{i}": p for i, p in enumerate(papers) if p.brief}
    if not stage.enabled or stage.provider == "none" or not briefed:
        return {}
    schema = {
        "type": "object",
        "properties": {
            "themes": {"type": "array", "items": {"type": "string"}},
            "start_with": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"id": {"type": "string"}, "why": {"type": "string"}},
                    "required": ["id", "why"],
                },
            },
        },
        "required": ["themes", "start_with"],
    }
    items = [
        {"id": i, "title": p.title, "group": p.group, "score": p.score, "one_line": p.brief.get("one_line", "")}
        for i, p in briefed.items()
    ]
    try:
        raw = ask(
            stage,
            ledger,
            _fill(prompt_file(st, "overview.md"), st),
            "Write today's overview.\n\n" + json.dumps(items, ensure_ascii=False),
            schema,
            "overview",
        )
    except AuthError:
        raise
    except Exception as exc:
        log.warning("overview failed: %s", exc)
        return {}
    if not isinstance(raw, dict):
        return {}
    themes = raw.get("themes")
    picks = raw.get("start_with")
    return {
        "themes": [t for t in themes if isinstance(t, str)][:5] if isinstance(themes, list) else [],
        "start_with": [
            (briefed[r["id"]], str(r.get("why", "")))
            for r in (picks if isinstance(picks, list) else [])
            if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"] in briefed
        ][:3],
    }


def draft_profile(st: Settings, ledger: Ledger, description: str, seeds: list[Paper], packs: list[str]) -> dict:
    stage = st.stages["brief"]
    schema = {
        "type": "object",
        "properties": {
            "description": {"type": "string"},
            "keywords": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}, "terms": {"type": "array", "items": {"type": "string"}}},
                    "required": ["name", "terms"],
                },
            },
            "authors": {"type": "array", "items": {"type": "string"}},
            "packs": {"type": "array", "items": {"type": "string", "enum": packs}},
        },
        "required": ["description", "keywords", "authors", "packs"],
    }
    system = prompt_file(st, "profile_draft.md").replace("{{PACKS}}", ", ".join(packs))
    papers = [{"title": p.title, "venue": p.venue, "abstract": p.abstract[:1200]} for p in seeds]
    prompt = f"My description:\n{description}\n\nPapers I like:\n" + json.dumps(papers, ensure_ascii=False)
    return ask(stage, ledger, system, prompt, schema, "draft profile")
