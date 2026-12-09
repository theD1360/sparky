"""Plans: documents with ``kind: "plan"`` whose progress lives in provenance.

A plan is an ordinary generated document (see ``documents.py``): its markdown is rendered
from structured fields by ``save_plan``, chunked and embedded like any document, and is
content-addressed, so it never changes after it is saved. What changes during a run is the
STATE, kept in the document row's ``provenance`` and never re-embedded:

* ``kind = "plan"``, ``title``, ``goal``;
* ``plan_status``: ``draft`` | ``approved`` | ``in_progress`` | ``done`` | ``abandoned``;
* ``steps``: ``[{id, text, status, note, updated_at}]``, status ``pending`` | ``in_progress``
  | ``completed`` | ``skipped``;
* ``chats``: ``[{chat_id, started_at, ended_at}]`` of the chats that ran it and
  ``active_chat_id``: the one chat now running it (at most one).
* ``run_log``: ``[{step_id, note, status, chat_id, at}]``, the notes Sparky recorded with
  ``note_plan_step`` while running it (last 200, oldest first; see ``plan_log.py``). The latest
  note of a step is also its ``note``.

* versions: an edit makes a NEW document (new text, passages and embeddings) with
  ``previous_version_id``, the stable ``plan_id`` (the first version's id; absent on the first
  version itself), ``plan_author`` (``user`` | ``sparky``) and ``version_note``. A version that
  a newer one replaced has ``superseded_by``; only the version with neither ``superseded_by``
  nor ``proposed_for`` is "the plan" (listed, searched, run). A proposed edit of an approved
  plan (what ``update_plan_text`` makes) is a draft version with ``proposed_for`` = the version
  it would replace: hidden until the user approves it, and the approved version keeps running.
  Step state (status, note) carries over by step id; ids are ``s1``, ``s2`` ... from the
  counter ``step_seq`` and never reused.

A draft is a generated, unreviewed document: not searched or cited, and deleted with the chat
that wrote it. Approving it sets ``reviewed = true`` (the existing rule for documents Sparky
wrote). Everything here is scoped by ``user_id``; a plan that is not the caller's is "not found".
Plan text is model output and untrusted: it is shown through the safe Markdown component and
quoted as data when a plan is run.
"""

from __future__ import annotations

import difflib
import hashlib
import logging
import re
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from knowledge_graph import documents as _documents

logger = logging.getLogger(__name__)

PLANS_COLLECTION = "Plans"
KIND_PLAN = "plan"

DRAFT, APPROVED, IN_PROGRESS, DONE, ABANDONED = (
    "draft", "approved", "in_progress", "done", "abandoned",
)
SUPERSEDED = "superseded"  # reported (not stored) for a version a newer one replaced
PLAN_STATUSES = (DRAFT, APPROVED, IN_PROGRESS, DONE, ABANDONED)
RUNNABLE = (APPROVED, IN_PROGRESS)
STEP_STATUSES = ("pending", "in_progress", "completed", "skipped")
FINISHED_STEP = ("completed", "skipped")

MAX_STEPS = 50
MAX_STEP_CHARS = 300
MAX_GOAL_CHARS = 2000
MAX_SECTION_CHARS = 6000
MAX_CHATS_KEPT = 20
MAX_ALIASES = 4
MAX_NOTE_CHARS = 300
MAX_VERSIONS = 100
AUTHORS = ("user", "sparky")

# The owner of the plan a run may sync. Autonomous (scheduled) runs have no ``CURRENT_USER_ID``
# on purpose (no memory is read or learned for them), but a plan run still has to write its
# progress to its owner's plan, and only that: the orchestrator sets this for each turn.
CURRENT_PLAN_USER: ContextVar[Optional[str]] = ContextVar("current_plan_user", default=None)


class PlanError(Exception):
    """A plan operation that cannot be done; ``str(e)`` is safe to show the user."""


class PlanNotFound(PlanError):
    pass


class PlanInvalid(PlanError):
    """The edit's fields are not acceptable (too long, no steps, ...)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _line(text: Any) -> str:
    return " ".join(str(text or "").split())


# -- making a plan ------------------------------------------------------------------------


def validate_plan_fields(
    title: str,
    goal: str,
    steps: Any,
    approach: str = "",
    risks: str = "",
    success_criteria: str = "",
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Normalise the fields of ``save_plan``: ``(fields, None)`` or ``(None, error text)``."""
    title = _line(title)
    if not 1 <= len(title) <= _documents.MAX_TITLE_CHARS:
        return None, f"the title must be 1 to {_documents.MAX_TITLE_CHARS} characters"
    goal = " ".join(str(goal or "").split())
    if not 1 <= len(goal) <= MAX_GOAL_CHARS:
        return None, f"the goal must be 1 to {MAX_GOAL_CHARS} characters"
    if isinstance(steps, str) or not isinstance(steps, (list, tuple)):
        return None, "steps must be a list of strings, one action per step"
    cleaned: List[str] = []
    ids: List[Optional[str]] = []
    for raw in steps:
        step_id = None
        if isinstance(raw, dict):  # {id?, text} from the editor
            step_id = _line(raw.get("id")) or None
            raw = raw.get("text")
        step = _line(raw)
        step = re.sub(r"^(?:\d+[.)]|[-*])\s+", "", step)  # a numbered or bulleted step: drop the marker
        # ... and a "Step 2:" / "Draft checklist step 2 -" label the model put in front of the action
        step = re.sub(
            r"^(?:(?:draft|checklist|plan|action)\s+){0,2}step\s*\d+\s*[:.)\-–—]\s*", "", step, flags=re.I
        )
        if not step:
            continue
        if len(step) > MAX_STEP_CHARS:
            return None, f"each step must be at most {MAX_STEP_CHARS} characters (split long steps)"
        cleaned.append(step)
        ids.append(step_id)
    if not cleaned:
        return None, "give at least one step"
    if len(cleaned) > MAX_STEPS:
        return None, f"a plan has at most {MAX_STEPS} steps"
    sections: Dict[str, str] = {}
    for name, value in (("approach", approach), ("risks", risks), ("success_criteria", success_criteria)):
        text = "\n".join(line.rstrip() for line in str(value or "").strip().splitlines())
        if len(text) > MAX_SECTION_CHARS:
            return None, f"{name.replace('_', ' ')} must be at most {MAX_SECTION_CHARS} characters"
        sections[name] = text
    return {"title": title, "goal": goal, "steps": cleaned, "step_ids": ids, **sections}, None


def render_plan_markdown(fields: Dict[str, Any], version_marker: Optional[int] = None) -> str:
    """The one markdown shape of every plan: title, goal, approach, risks, success criteria
    (the last three only when given) and the numbered steps."""
    out = [f"# {fields['title']}", "", "## Goal", "", fields["goal"], ""]
    if fields.get("approach"):
        out += ["## Approach", "", fields["approach"], ""]
    out += ["## Steps", ""]
    out += [f"{i}. {step}" for i, step in enumerate(fields["steps"], 1)]
    out.append("")
    if fields.get("risks"):
        out += ["## Risks", "", fields["risks"], ""]
    if fields.get("success_criteria"):
        out += ["## Success criteria", "", fields["success_criteria"], ""]
    if version_marker:  # only to keep the bytes of a version distinct (see ``edit_plan``)
        out += [f"<!-- plan version {version_marker} -->", ""]
    return "\n".join(out)


def initial_steps(step_texts: List[str]) -> List[Dict[str, Any]]:
    return [
        {"id": f"s{i}", "text": text, "status": "pending", "note": "", "updated_at": None}
        for i, text in enumerate(step_texts, 1)
    ]


async def save_plan(
    title: str,
    goal: str,
    steps: Any,
    approach: str = "",
    risks: str = "",
    success_criteria: str = "",
    collection: str = "",
    *,
    user_id: Optional[str],
    thread_id: Optional[str],
    store: Any,
    embed_batch: Callable[[List[str]], List[List[float]]],
    delegate: bool = False,
) -> str:
    """Store a DRAFT plan (a generated, unreviewed document of kind ``plan``). Returns the
    text for the model; never raises. A success result carries ``plan_id:`` and
    ``plan_name:`` lines, which the web UI reads to show the plan card."""
    if not user_id:
        return "Error: there is no user in this run, so there is nowhere to save a plan."
    if delegate:
        return (
            "Error: this chat is with a delegate typing from the owner's account, so I do "
            "not write plans into the owner's store. Nothing was saved."
        )
    fields, problem = validate_plan_fields(title, goal, steps, approach, risks, success_criteria)
    if fields is None:
        return f"Error: {problem}. Nothing was saved."
    try:
        wanted = _line(collection)
        if wanted.lower() == PLANS_COLLECTION.lower():
            wanted = ""
        if wanted and wanted.lower() != "unsorted":
            # plans are never shared: only the user's own collections
            colls = [c for c in await store.list_collections(user_id) if not c.get("team_id")]
            match = next((c for c in colls if c["name"].lower() == wanted.lower()), None)
            if match is None:
                listing = ", ".join(sorted((c["name"] for c in colls), key=str.lower)) or "none yet"
                return (
                    f"Error: there is no collection named '{wanted[:60]}'. The user's collections: "
                    f"{listing}. Nothing was saved; use one of these names or leave it empty."
                )
            cid, cname = str(match["id"]), match["name"]
        elif wanted:
            cid, cname = None, "Unsorted"
        else:
            made = await store.get_or_create_collection(user_id, PLANS_COLLECTION)
            cid, cname = str(made["id"]), made["name"]
        markdown = render_plan_markdown(fields)
        result = await _documents.ingest_document(
            user_id, _documents.slugify_title(fields["title"]), markdown.encode("utf-8"),
            store=store, embed_batch=embed_batch, collection_id=cid, source="generated",
            thread_id=thread_id,
            extra_provenance={
                "kind": KIND_PLAN, "plan_status": DRAFT, "title": fields["title"],
                "goal": fields["goal"], "steps": initial_steps(fields["steps"]),
                "approach": fields["approach"], "risks": fields["risks"],
                "success_criteria": fields["success_criteria"], "plan_author": "sparky",
                "step_seq": len(fields["steps"]), "chats": [], "created_at": _now(),
            },
        )
    except _documents.DocumentError as e:
        return f"Error: could not save the plan ({e})."
    except Exception as e:
        logger.warning("save_plan failed: %s: %s", type(e).__name__, e, exc_info=True)
        return f"Error: saving the plan failed ({type(e).__name__})."
    if result.status == "full":
        return (
            f"Error: the user already holds the maximum of {_documents.documents_max()} "
            "documents; nothing was saved."
        )
    if result.status == "unchanged":
        note = "This exact plan is already saved"
    else:
        note = f"Saved the plan as a draft in the collection '{cname}'"
    return (
        f"{note}.\nplan_id: {result.doc_id}\nplan_name: {result.filename}\nsteps: {len(fields['steps'])}\n"
        "The chat now shows a plan card. The plan is a DRAFT: the user has to approve it before "
        "it can run, and it is not searched or cited until then. Do not carry the plan out. "
        f"Tell the user its name ({result.filename}) and that they can approve it on the card, "
        f"then run it with /execute-plan {result.filename}."
    )


# -- reading ------------------------------------------------------------------------------


def _as_json(value: Any) -> Any:
    if isinstance(value, str):
        import json

        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def is_plan(row: Optional[Dict[str, Any]]) -> bool:
    return bool(row) and row.get("kind") == KIND_PLAN


def _stored_status(row: Dict[str, Any]) -> str:
    return row.get("plan_status") if row.get("plan_status") in PLAN_STATUSES else DRAFT


def plan_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """The API shape of a plan from a ``get_document`` / ``list_documents`` row."""
    steps = _as_json(row.get("steps")) or []
    steps = [
        {
            "id": str(s.get("id") or ""),
            "text": str(s.get("text") or ""),
            "status": s.get("status") if s.get("status") in STEP_STATUSES else "pending",
            "note": str(s.get("note") or ""),
            "updated_at": s.get("updated_at"),
        }
        for s in steps
        if isinstance(s, dict)
    ]
    counts = {name: sum(1 for s in steps if s["status"] == name) for name in STEP_STATUSES}
    view: Dict[str, Any] = {
        "id": str(row["id"]),
        "name": row.get("filename"),
        "title": row.get("title") or row.get("filename"),
        "goal": row.get("goal"),
        "status": SUPERSEDED if row.get("superseded_by") else _stored_status(row),
        "reviewed": bool(row.get("reviewed")),
        "collection_id": row.get("collection_id") or None,
        "created_at": row.get("uploaded_at"),
        "chat_id": row.get("chat_id"),
        "active_chat_id": row.get("active_chat_id") or None,
        "plan_id": row.get("plan_id") or str(row["id"]),
        "previous_version_id": row.get("previous_version_id") or None,
        "author": row.get("plan_author") if row.get("plan_author") in AUTHORS else "sparky",
        "is_latest": not (row.get("superseded_by") or row.get("proposed_for")),
        "proposed_for": row.get("proposed_for") or None,
        "note": str(row.get("version_note") or ""),
        "steps": steps,
        "step_counts": {"total": len(steps), **counts},
    }
    if row.get("superseded_by"):
        view["status_at_replacement"] = _stored_status(row)
    if "chats" in row:
        view["chats"] = _as_json(row.get("chats")) or []
    return view


async def _get_plan_row(store: Any, user_id: str, plan_id: Any) -> Dict[str, Any]:
    try:
        parsed = plan_id if isinstance(plan_id, uuid.UUID) else uuid.UUID(str(plan_id))
    except ValueError:
        raise PlanNotFound("Plan not found")
    row = await store.get_document(user_id, parsed)
    if not is_plan(row):
        raise PlanNotFound("Plan not found")
    return row


async def get_plan(store: Any, user_id: str, plan_id: Any) -> Dict[str, Any]:
    return plan_view(await _get_plan_row(store, user_id, plan_id))


async def list_plans(store: Any, user_id: str) -> List[Dict[str, Any]]:
    rows = await store.list_documents(user_id, kind=KIND_PLAN)
    return [plan_view(r) for r in rows if is_plan(r)]


async def plan_markdown(store: Any, user_id: str, plan_id: Any) -> str:
    """The plan's text, from its passages."""
    chunks = await store.list_doc_chunks(user_id, uuid.UUID(str(plan_id)))
    return "\n\n".join((c.get("text") or "").strip() for c in chunks if c.get("text"))


# -- versions -----------------------------------------------------------------------------


def _uuid(plan_id: Any) -> uuid.UUID:
    try:
        return plan_id if isinstance(plan_id, uuid.UUID) else uuid.UUID(str(plan_id))
    except ValueError:
        raise PlanNotFound("Plan not found")


async def _chain(store: Any, user_id: str, row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every stored version of the plan ``row`` belongs to, oldest first (proposals included)."""
    root = _uuid(row.get("plan_id") or row["id"])
    return [r for r in await store.list_plan_versions(user_id, root) if is_plan(r)]


def _is_head(row: Dict[str, Any]) -> bool:
    return not (row.get("superseded_by") or row.get("proposed_for"))


async def _head_row(store: Any, user_id: str, row: Dict[str, Any]) -> Dict[str, Any]:
    """The current version of the plan ``row`` belongs to (``row`` itself when it is current)."""
    if _is_head(row):
        return row
    heads = [r for r in await _chain(store, user_id, row) if _is_head(r)]
    return heads[-1] if heads else row


async def _resolve(store: Any, user_id: str, plan_id: Any, allow_proposal: bool = False) -> Dict[str, Any]:
    """The plan row an operation acts on: the current version of the plan ``plan_id`` names
    (any of its version ids does). A proposed edit stays itself when ``allow_proposal``."""
    row = await _get_plan_row(store, user_id, plan_id)
    if allow_proposal and row.get("proposed_for"):
        return row
    return await _head_row(store, user_id, row)


def _first_int(text: Any) -> int:
    m = re.search(r"\d+", str(text or ""))
    return int(m.group()) if m else 0


_SECTIONS = re.compile(r"^## (Goal|Approach|Steps|Risks|Success criteria)[ \t]*$", re.M)


def parse_plan_markdown(markdown: str) -> Dict[str, str]:
    """The sections of a plan's markdown by name (``goal``, ``approach``, ``steps``, ``risks``,
    ``success_criteria``), for plans saved before those fields were kept in the state."""
    marks = list(_SECTIONS.finditer(markdown or ""))
    out: Dict[str, str] = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(markdown)
        out[m.group(1).lower().replace(" ", "_")] = markdown[m.end():end].strip()
    return out


def plan_fields(row: Dict[str, Any], markdown: str = "") -> Dict[str, str]:
    """The editable text fields of a plan: title, goal, approach, risks, success_criteria."""
    parsed: Optional[Dict[str, str]] = None
    out = {"title": row.get("title") or row.get("filename") or "", "goal": row.get("goal") or ""}
    for name in ("approach", "risks", "success_criteria"):
        if row.get(name) is not None:
            out[name] = row[name]
        else:
            parsed = parsed if parsed is not None else parse_plan_markdown(markdown)
            out[name] = parsed.get(name, "")
    return out


def match_steps(old: List[Dict[str, Any]], items: List[Dict[str, Any]], seq: int) -> Tuple[List[Dict[str, str]], int]:
    """New steps ``[{id, text}]`` for the edited ``items`` (``{id?, text}``), reusing the ids of
    ``old`` steps: first an id the editor sent, then the same text, then the same position when
    the wording is still similar (a reword). Everything else is a new step with the next id
    (``seq`` is the highest number used so far); old steps nothing matched are dropped."""
    by_id = {s["id"]: s for s in old}
    chosen: List[Optional[str]] = [None] * len(items)
    used: set = set()
    for i, item in enumerate(items):
        sid = item.get("id")
        if sid in by_id and sid not in used:
            chosen[i] = sid
            used.add(sid)
    for i, item in enumerate(items):
        if chosen[i] is None:
            hit = next((s for s in old if s["id"] not in used and _line(s["text"]) == _line(item["text"])), None)
            if hit:
                chosen[i] = hit["id"]
                used.add(hit["id"])
    for i, item in enumerate(items):
        if chosen[i] is None and i < len(old) and old[i]["id"] not in used:
            ratio = difflib.SequenceMatcher(None, _line(old[i]["text"]).lower(), _line(item["text"]).lower()).ratio()
            if ratio >= 0.5:
                chosen[i] = old[i]["id"]
                used.add(old[i]["id"])
    out: List[Dict[str, str]] = []
    for i, item in enumerate(items):
        if chosen[i] is None:
            seq += 1
            chosen[i] = f"s{seq}"
        out.append({"id": chosen[i], "text": item["text"]})
    return out, seq


def carry_steps(old: List[Dict[str, Any]], new: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """The full steps for ``new`` (``{id, text}``): status and note carried over from the old
    step with the same id (a reworded step keeps its old wording in ``aliases``, so a run that
    started before the edit still reports), a step with a new id starts pending."""
    by_id = {s["id"]: s for s in old}
    out: List[Dict[str, Any]] = []
    for n in new:
        o = by_id.get(n["id"])
        step: Dict[str, Any] = {
            "id": n["id"], "text": n["text"], "status": "pending", "note": "", "updated_at": None,
        }
        if o is not None:
            step.update(status=o.get("status") or "pending", note=o.get("note") or "", updated_at=o.get("updated_at"))
            aliases = [a for a in (o.get("aliases") or []) if isinstance(a, str)]
            if _line(o.get("text")) != _line(n["text"]):
                aliases.insert(0, str(o.get("text") or ""))
            aliases = [a for a in dict.fromkeys(aliases) if _line(a) != _line(n["text"])][:MAX_ALIASES]
            if aliases:
                step["aliases"] = aliases
        out.append(step)
    return out


def carry_status(old_status: Optional[str], steps: List[Dict[str, Any]]) -> str:
    """The plan status of a new version: the old status, except that a plan whose steps are
    all finished is done and a done plan with a step added is approved again."""
    status = old_status if old_status in PLAN_STATUSES else DRAFT
    if status in (APPROVED, IN_PROGRESS, DONE):
        if steps and all(s.get("status") in FINISHED_STEP for s in steps):
            return DONE
        if status == DONE:
            return APPROVED
    return status


async def _adopt(store: Any, user_id: str, head: Dict[str, Any], new_id: Any) -> Dict[str, Any]:
    """Make the version ``new_id`` (hidden until now, ``proposed_for`` = ``head``) the current
    version of the plan in place of ``head``. The state of ``head`` as it is NOW (read under the
    row lock, so a step ticked off a moment ago counts) carries over: step status and notes by id,
    the plan status, the active chat and the chats. A run in progress goes on with the new steps."""
    new_id = _uuid(new_id)
    captured: Dict[str, Any] = {}

    def retire(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if prov.get("superseded_by"):
            raise PlanError("This plan was changed meanwhile. Reopen it and try again.")
        captured.update(prov)
        return {"superseded_by": str(new_id), "active_chat_id": None}

    if await store.update_document_provenance(user_id, head["id"], retire, kind=KIND_PLAN) is None:
        raise PlanNotFound("Plan not found")
    try:
        def promote(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            old_steps = [s for s in (_as_json(captured.get("steps")) or []) if isinstance(s, dict)]
            texts = [{"id": s.get("id"), "text": s.get("text")} for s in (_as_json(prov.get("steps")) or []) if isinstance(s, dict)]
            steps = carry_steps(old_steps, texts)
            status = carry_status(captured.get("plan_status"), steps)
            patch: Dict[str, Any] = {
                "proposed_for": None, "steps": steps, "plan_status": status,
                "chats": [c for c in (_as_json(captured.get("chats")) or []) if isinstance(c, dict)],
            }
            if captured.get("run_log"):  # the run log is the plan's, whatever version it is on
                patch["run_log"] = captured["run_log"]
            for key in ("approved_at", "abandoned_at"):
                if captured.get(key):
                    patch[key] = captured[key]
            if status == DONE:
                patch.update(finished_at=captured.get("finished_at") or _now(), chats=_close_chats(captured))
            elif captured.get("active_chat_id"):
                patch["active_chat_id"] = captured["active_chat_id"]
            return patch

        if await store.update_document_provenance(user_id, new_id, promote, kind=KIND_PLAN) is None:
            raise PlanNotFound("Plan not found")
        if plan_view(await store.get_document(user_id, new_id))["status"] != DRAFT:
            await store.set_document_reviewed(user_id, new_id, True)
    except Exception:
        # undo the retirement so the plan never goes missing from the list
        await store.update_document_provenance(
            user_id, head["id"],
            lambda prov: {"superseded_by": None, "active_chat_id": captured.get("active_chat_id")},
            kind=KIND_PLAN,
        )
        raise
    return await get_plan(store, user_id, new_id)


async def _drop_stale_proposals(store: Any, user_id: str, chain: List[Dict[str, Any]], base_id: Any, keep: Any = None) -> None:
    """Delete the proposed edits of the version ``base_id`` (never the one ``keep``)."""
    for r in chain:
        if str(r.get("proposed_for") or "") == str(base_id) and str(r["id"]) != str(keep):
            try:
                await _documents.remove_document(user_id, r["id"], store=store)
            except Exception:
                logger.warning("could not delete a stale plan proposal", exc_info=True)


async def edit_plan(
    store: Any,
    user_id: str,
    plan_id: Any,
    changes: Dict[str, Any],
    *,
    author: str,
    embed_batch: Callable[[List[str]], List[List[float]]],
    thread_id: Optional[str] = None,
    note: str = "",
) -> Dict[str, Any]:
    """Edit a plan: a NEW version (new document, passages and embeddings).

    ``changes`` holds any of ``title``, ``goal``, ``approach``, ``risks``, ``success_criteria``
    (None or missing = unchanged) and ``steps`` (strings or ``{id?, text}``; missing = unchanged).
    Step state carries over by id (``match_steps``). ``author`` is ``user`` (the viewer: the new
    version is the plan at once, status carried over) or ``sparky`` (``update_plan_text``: an
    edit of an approved, running or finished plan is only PROPOSED, a draft version that
    ``approve_plan`` turns into the current one; the approved version keeps being the one that
    runs; a draft plan is edited directly). Returns ``{"plan": view, "proposal": bool,
    "changed": bool}``; ``PlanError`` for anything that cannot be done."""
    if author not in AUTHORS:
        raise PlanError("unknown author")
    row = await _get_plan_row(store, user_id, plan_id)
    chain = await _chain(store, user_id, row)
    head = await _head_row(store, user_id, row)
    if author == "user" and str(row["id"]) != str(head["id"]):
        raise PlanError("This is not the latest version of the plan. Open the latest version to edit it.")
    head_status = plan_view(head)["status"]
    if head_status == ABANDONED:
        raise PlanError("An abandoned plan cannot be edited.")
    if len([r for r in chain if not r.get("proposed_for")]) >= MAX_VERSIONS:
        raise PlanError(f"A plan keeps at most {MAX_VERSIONS} versions.")

    head_markdown = await plan_markdown(store, user_id, head["id"])
    merged = plan_fields(head, head_markdown)
    for name in ("title", "goal", "approach", "risks", "success_criteria"):
        if changes.get(name) is not None:
            merged[name] = changes[name]
    head_steps = [s for s in plan_view(head)["steps"]]
    items = changes.get("steps")
    if items is None:
        items = [{"id": s["id"], "text": s["text"]} for s in head_steps]
    fields, problem = validate_plan_fields(
        merged["title"], merged["goal"], items, merged["approach"], merged["risks"], merged["success_criteria"]
    )
    if fields is None:
        raise PlanInvalid(problem or "invalid plan")
    markdown = render_plan_markdown(fields)
    raw_head = await store.get_document(user_id, head["id"])
    if hashlib.sha256(markdown.encode("utf-8")).hexdigest() == (raw_head or {}).get("doc_hash"):
        return {"plan": await get_plan(store, user_id, head["id"]), "proposal": False, "changed": False}

    seq = max(_first_int(head.get("step_seq")), *[_first_int(s["id"]) for s in head_steps], 0)
    new_steps, seq = match_steps(
        head_steps, [{"id": i, "text": t} for i, t in zip(fields["step_ids"], fields["steps"])], seq
    )
    proposal = author == "sparky" and head_status in (APPROVED, IN_PROGRESS, DONE)
    extra = {
        "kind": KIND_PLAN, "plan_status": DRAFT, "title": fields["title"], "goal": fields["goal"],
        "approach": fields["approach"], "risks": fields["risks"], "success_criteria": fields["success_criteria"],
        "steps": carry_steps(head_steps, new_steps), "step_seq": seq, "chats": [], "created_at": _now(),
        "plan_id": str(head.get("plan_id") or head["id"]), "previous_version_id": str(head["id"]),
        "plan_author": author, "version_note": " ".join(str(note or "").split())[:MAX_NOTE_CHARS],
        "proposed_for": str(head["id"]),  # hidden until adopted (at once for a direct edit)
    }
    chat_for_new = thread_id if proposal else head.get("chat_id")  # a direct version lives and dies with its plan
    result = None
    for marker in (None, len(chain) + 1):
        result = await _documents.ingest_document(
            user_id, _documents.slugify_title(fields["title"]),
            render_plan_markdown(fields, marker).encode("utf-8"),
            store=store, embed_batch=embed_batch, collection_id=head.get("collection_id"),
            source="generated", thread_id=chat_for_new, extra_provenance=extra,
        )
        if result.status != "unchanged":
            break
        existing = str(result.doc_id)
        if existing == str(head["id"]):
            return {"plan": await get_plan(store, user_id, head["id"]), "proposal": False, "changed": False}
        pending = next((r for r in chain if str(r["id"]) == existing and str(r.get("proposed_for") or "") == str(head["id"])), None)
        if pending is not None and proposal:
            return {"plan": await get_plan(store, user_id, existing), "proposal": True, "changed": False}
        # the same bytes as an older version (a revert) or another plan: keep them distinct
    if result is None or result.status == "unchanged":
        raise PlanError("This edit matches a stored text exactly and could not be saved as a version.")
    if result.status == "full":
        raise PlanError(f"You already hold the maximum of {_documents.documents_max()} documents.")
    if proposal:
        await _drop_stale_proposals(store, user_id, chain, head["id"], keep=result.doc_id)
        return {"plan": await get_plan(store, user_id, result.doc_id), "proposal": True, "changed": True}
    plan = await _adopt(store, user_id, head, result.doc_id)
    await _drop_stale_proposals(store, user_id, chain, head["id"])
    return {"plan": plan, "proposal": False, "changed": True}


async def plan_detail(store: Any, user_id: str, plan_id: Any) -> Dict[str, Any]:
    """``get_plan`` plus where this version sits: ``version`` (1 = first; None for a proposed
    edit), ``version_count``, ``latest_id``, and ``proposal`` (the pending proposed edit of the
    current version: id, created_at, author, note, title) or None."""
    row = await _get_plan_row(store, user_id, plan_id)
    view = plan_view(row)
    if "chats" not in view:
        view["chats"] = _as_json(row.get("chats")) or []
    from knowledge_graph.plan_log import log_view

    view["log"] = log_view(row, view["steps"])
    chain = await _chain(store, user_id, row)
    numbered = [r for r in chain if not r.get("proposed_for")]
    head = next(iter(reversed([r for r in chain if _is_head(r)])), row)
    pending = [r for r in chain if str(r.get("proposed_for") or "") == str(head["id"])]
    view["version"] = next((i + 1 for i, r in enumerate(numbered) if str(r["id"]) == str(row["id"])), None)
    view["version_count"] = len(numbered)
    view["latest_id"] = str(head["id"])
    view["proposal"] = None
    if pending:
        p = plan_view(pending[-1])
        view["proposal"] = {
            "id": p["id"], "created_at": p["created_at"], "author": p["author"], "note": p["note"], "title": p["title"],
        }
    return view


async def list_versions(store: Any, user_id: str, plan_id: Any) -> List[Dict[str, Any]]:
    """The versions of a plan, newest first: id, version number (None for a proposed edit),
    created_at, author (``user`` | ``sparky``), status, step_count, title, note, is_latest and
    proposal (a proposed edit nobody approved yet)."""
    row = await _get_plan_row(store, user_id, plan_id)
    chain = await _chain(store, user_id, row)
    n = 0
    out = []
    for r in chain:
        v = plan_view(r)
        if not r.get("proposed_for"):
            n += 1
        out.append(
            {
                "id": v["id"], "version": None if r.get("proposed_for") else n,
                "created_at": v["created_at"], "author": v["author"], "status": v["status"],
                "step_count": v["step_counts"]["total"], "title": v["title"], "note": v["note"],
                "is_latest": v["is_latest"], "proposal": bool(r.get("proposed_for")),
            }
        )
    return list(reversed(out))


async def update_plan_text(
    plan: str,
    title: str = "",
    goal: str = "",
    steps: Any = None,
    approach: str = "",
    risks: str = "",
    success_criteria: str = "",
    note: str = "",
    *,
    user_id: Optional[str],
    thread_id: Optional[str],
    store: Any,
    embed_batch: Callable[[List[str]], List[List[float]]],
    delegate: bool = False,
) -> str:
    """The ``update_plan_text`` tool: propose an edit of the user's plan. Only the fields given
    change (an empty string leaves a field as it is; ``steps`` replaces the whole list). An
    approved, running or finished plan is never changed directly: the edit is saved as a new
    DRAFT version the user approves, and the approved version stays the runnable one. Never
    raises. A success result carries ``plan_id:`` (the version the card shows) and
    ``plan_name:`` lines."""
    if not user_id:
        return "Error: there is no user in this run, so there is no plan to edit."
    if delegate:
        return (
            "Error: this chat is with a delegate typing from the owner's account, so I do not "
            "change plans in the owner's store. Nothing was changed."
        )
    try:
        found, _ = await find_plan_by_name(store, user_id, _line(plan))
        if found is None:
            return f"Error: there is no plan named '{_line(plan)[:80]}'. Nothing was changed."
        changes: Dict[str, Any] = {
            k: v for k, v in (("title", title), ("goal", goal), ("approach", approach),
                              ("risks", risks), ("success_criteria", success_criteria)) if v
        }
        if steps is not None:
            if isinstance(steps, str) or not isinstance(steps, (list, tuple)):
                return "Error: steps must be a list of strings, the whole new list. Nothing was changed."
            changes["steps"] = list(steps)
        if not changes:
            return "Error: give at least one field to change (title, goal, steps, approach, risks or success_criteria)."
        out = await edit_plan(
            store, user_id, found["id"], changes, author="sparky", embed_batch=embed_batch,
            thread_id=thread_id, note=note,
        )
    except PlanError as e:
        return f"Error: {e}. Nothing was changed."
    except _documents.DocumentError as e:
        return f"Error: could not save the edit ({e})."
    except Exception as e:
        logger.warning("update_plan_text failed: %s: %s", type(e).__name__, e, exc_info=True)
        return f"Error: the edit failed ({type(e).__name__})."
    result = out["plan"]
    if not out["changed"] and not out["proposal"]:
        return f"Nothing changed: the plan already reads that way.\nplan_name: {result['name']}"
    if out["proposal"]:
        return (
            f"Saved the edit as a proposed new version of '{result['name']}'. It is a DRAFT version: the "
            "plan that is approved stays exactly as it is, and keeps running, until the user approves the new "
            f"version.\nplan_id: {result['id']}\nplan_name: {result['name']}\nsteps: {len(result['steps'])}\n"
            "The chat now shows the proposed version with Approve, Discard and Compare. Do not carry the "
            "change out yourself. Tell the user briefly what you changed and that they can approve it on the card."
        )
    return (
        f"Saved the edit as a new version of the draft plan '{result['name']}'.\nplan_id: {result['id']}\n"
        f"plan_name: {result['name']}\nsteps: {len(result['steps'])}\n"
        "The plan is still a DRAFT: the user approves it on the plan card before it can run."
    )


# -- state changes ------------------------------------------------------------------------


async def _change(store: Any, user_id: str, plan_id: Any, fn: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]) -> None:
    try:
        parsed = plan_id if isinstance(plan_id, uuid.UUID) else uuid.UUID(str(plan_id))
    except ValueError:
        raise PlanNotFound("Plan not found")
    prov = await store.update_document_provenance(user_id, parsed, fn, kind=KIND_PLAN)
    if prov is None:
        raise PlanNotFound("Plan not found")


def _refuse_superseded(row: Dict[str, Any], verb: str) -> None:
    if row.get("superseded_by"):
        raise PlanError(f"This version was replaced by a newer one and cannot be {verb}. Open the latest version.")


async def approve_plan(store: Any, user_id: str, plan_id: Any) -> Dict[str, Any]:
    """draft -> approved, and the document becomes reviewed (a source). Approving an
    approved plan changes nothing; an abandoned or finished one cannot be approved again.
    Approving a PROPOSED EDIT (a draft version made by ``update_plan_text``) makes it the
    plan's current version: it replaces the approved one, and a run in progress goes on
    with its steps (state carried over by step id)."""
    _refuse_superseded(await _get_plan_row(store, user_id, plan_id), "approved")
    row = await _resolve(store, user_id, plan_id, allow_proposal=True)
    if row.get("proposed_for"):
        head = await _head_row(store, user_id, row)
        if str(head["id"]) != str(row["proposed_for"]):
            raise PlanError(
                "This proposed edit is based on an older version of the plan. "
                "Discard it and ask for the change again."
            )
        return await _adopt(store, user_id, head, row["id"])
    status = plan_view(row)["status"]
    if status == DRAFT:
        def fn(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            if prov.get("plan_status") not in (DRAFT, None):
                return None
            return {"plan_status": APPROVED, "approved_at": _now()}

        await _change(store, user_id, row["id"], fn)
        for version in await _chain(store, user_id, row):  # the history is kept with the plan
            await store.set_document_reviewed(user_id, version["id"], True)
    elif status not in (APPROVED, IN_PROGRESS):
        raise PlanError(f"A plan that is {status.replace('_', ' ')} cannot be approved")
    return await get_plan(store, user_id, row["id"])


async def abandon_plan(store: Any, user_id: str, plan_id: Any) -> Dict[str, Any]:
    """Stop a plan the user no longer wants (any status but done). Keeps it, labelled."""
    _refuse_superseded(await _get_plan_row(store, user_id, plan_id), "abandoned")
    row = await _resolve(store, user_id, plan_id)
    status = plan_view(row)["status"]
    if status == DONE:
        raise PlanError("A finished plan cannot be abandoned")
    if status != ABANDONED:
        def fn(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            return {
                "plan_status": ABANDONED, "abandoned_at": _now(),
                "chats": _close_chats(prov), "active_chat_id": None,
            }

        await _change(store, user_id, row["id"], fn)
    return await get_plan(store, user_id, row["id"])


def _close_chats(prov: Dict[str, Any], note: Optional[str] = None) -> List[Dict[str, Any]]:
    """The ``chats`` list with the active chat's entry ended."""
    active = prov.get("active_chat_id")
    chats = [dict(c) for c in (_as_json(prov.get("chats")) or []) if isinstance(c, dict)]
    for c in chats:
        if c.get("chat_id") == active and not c.get("ended_at"):
            c["ended_at"] = _now()
            if note:
                c["note"] = note
    return chats


async def start_plan(
    store: Any, user_id: str, plan_id: Any, chat_id: str, *, unattended: bool = False
) -> Dict[str, Any]:
    """Run an approved (or in-progress) plan in ``chat_id``: it becomes the plan's one
    active chat (a chat that had it before is noted as moved) and the plan is in_progress.
    A chat runs one plan at a time: a different plan active in this chat is released
    (its chat link cleared, its steps and status kept). Raises ``PlanError`` for a draft,
    an abandoned or a finished plan.

    ``unattended`` (a scheduled run, nobody to ask): only the approved version of the plan
    runs, a finished plan starts over (every step pending again, so a recurring schedule works),
    and a plan another chat is running right now is NOT taken over unless that chat is itself an
    unattended run (a previous run that did not finish). Runs are noted in ``chats``."""
    chat_id = str(chat_id).split(":task:", 1)[0]
    row = await _resolve(store, user_id, plan_id)
    status = plan_view(row)["status"]
    if status == DRAFT:
        raise PlanError("This plan is a draft. Approve it first.")
    restart = unattended and status == DONE
    if status not in RUNNABLE and not restart:
        raise PlanError(f"This plan is {status.replace('_', ' ')}; only an approved plan can run.")
    active = row.get("active_chat_id")
    if unattended and active and active != chat_id:
        entries = [c for c in (_as_json(row.get("chats")) or []) if isinstance(c, dict) and c.get("chat_id") == active]
        if not (entries and entries[-1].get("unattended")):
            raise PlanError(
                "This plan is being run in another chat right now, so this scheduled run did not take it over."
            )

    # one plan per chat: release another plan that is active in this chat
    other = await store.find_plan_for_chat(user_id, chat_id)
    if other is not None and str(other) != str(row["id"]):
        await _change(
            store, user_id, other,
            lambda prov: {"chats": _close_chats(prov, "replaced by another plan"), "active_chat_id": None},
        )

    def fn(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        again = prov.get("plan_status") == DONE and restart
        if prov.get("plan_status") not in RUNNABLE and not again:
            raise PlanError("This plan can no longer be run.")
        chats = _close_chats(prov, "moved to another chat") if prov.get("active_chat_id") != chat_id else [
            dict(c) for c in (_as_json(prov.get("chats")) or []) if isinstance(c, dict)
        ]
        if prov.get("active_chat_id") != chat_id:
            chats.append(
                {
                    "chat_id": chat_id, "started_at": _now(), "ended_at": None,
                    "note": "scheduled run" if unattended else "", "unattended": bool(unattended),
                }
            )
        patch: Dict[str, Any] = {
            "plan_status": IN_PROGRESS, "active_chat_id": chat_id, "chats": chats[-MAX_CHATS_KEPT:],
        }
        if again:  # a new run of a finished plan
            patch["steps"] = [
                {**{k: v for k, v in dict(st).items() if k != "note"}, "status": "pending", "note": "", "updated_at": None}
                for st in (_as_json(prov.get("steps")) or []) if isinstance(st, dict)
            ]
            patch["finished_at"] = None
        return patch

    await _change(store, user_id, row["id"], fn)
    return await get_plan(store, user_id, row["id"])


# -- todo sync ----------------------------------------------------------------------------

_ID_PREFIX = re.compile(r"^\s*(?:\[(s\d+)\]|(s\d+)\s*[:.)])\s*\S", re.DOTALL)
TODO_STATUS = {"pending": "pending", "in_progress": "in_progress", "completed": "completed"}


def match_todos(steps: List[Dict[str, Any]], todos: Any) -> Dict[str, str]:
    """step id -> new status for the todos of a ``write_todos`` call that match a step by
    exact text (whitespace-normalised; a step's earlier wordings, ``aliases``, count too, so a
    run that started before a reword still reports) or by a leading step id (``[s2] ...``). A todo that
    matches nothing is chat-only; a step no todo names is not in the result. Each step is
    matched at most once, in order."""
    if not isinstance(todos, (list, tuple)):
        return {}
    by_id = {s["id"]: s for s in steps}
    taken: set = set()
    out: Dict[str, str] = {}
    for todo in todos:
        if not isinstance(todo, dict):
            continue
        content = _line(todo.get("content"))
        status = TODO_STATUS.get(todo.get("status"))
        if not content or status is None:
            continue
        step = next(
            (
                s for s in steps
                if s["id"] not in taken
                and (_line(s["text"]) == content or content in [_line(a) for a in (s.get("aliases") or [])])
            ),
            None,
        )
        if step is None:
            m = _ID_PREFIX.match(content)
            sid = (m.group(1) or m.group(2)) if m else None
            if sid in by_id and sid not in taken:
                step = by_id[sid]
        if step is None:
            continue
        taken.add(step["id"])
        out[step["id"]] = status
    return out


def apply_todo_statuses(prov: Dict[str, Any], updates: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """The provenance patch for ``updates`` (step id -> status), or None when nothing changes.
    A skipped step stays skipped; when every step is completed or skipped the plan is done."""
    steps = [dict(s) for s in (_as_json(prov.get("steps")) or []) if isinstance(s, dict)]
    changed = False
    for s in steps:
        new = updates.get(s.get("id"))
        if new is None or s.get("status") == new or s.get("status") == "skipped":
            continue
        s["status"] = new
        s["updated_at"] = _now()
        changed = True
    if not changed:
        return None
    patch: Dict[str, Any] = {"steps": steps}
    status = prov.get("plan_status")
    if steps and all(s.get("status") in FINISHED_STEP for s in steps):
        patch.update(plan_status=DONE, finished_at=_now(), chats=_close_chats(prov), active_chat_id=None)
    elif status == APPROVED:
        patch["plan_status"] = IN_PROGRESS
    return patch


async def sync_todos(store: Any, user_id: str, chat_id: str, todos: Any) -> Optional[Dict[str, Any]]:
    """Write the step changes of a ``write_todos`` call back to the plan active in
    ``chat_id`` (None when the chat has no active plan or nothing changed). Never raises."""
    try:
        if not user_id or not chat_id or not isinstance(todos, (list, tuple)):
            return None
        plan_id = await store.find_plan_for_chat(user_id, chat_id)
        if plan_id is None:
            return None
        result: Dict[str, Any] = {}

        def fn(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            if prov.get("plan_status") not in RUNNABLE or prov.get("active_chat_id") != str(chat_id).split(":task:", 1)[0]:
                return None
            steps = [s for s in (_as_json(prov.get("steps")) or []) if isinstance(s, dict)]
            patch = apply_todo_statuses(prov, match_todos(steps, todos))
            if patch:
                result.update(patch)
            return patch

        await store.update_document_provenance(user_id, plan_id, fn, kind=KIND_PLAN)
        return result or None
    except Exception:
        logger.warning("could not sync a todo list to its plan", exc_info=True)
        return None


# -- finding a plan by name ---------------------------------------------------------------


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _line(text).lower()).strip("-")


def match_plans(plans: List[Dict[str, Any]], name: str) -> List[Dict[str, Any]]:
    """Plans for a typed name, best match tier first, most recent first within it (the
    input order is newest first). Tiers: the id; the exact file name or title; the same
    ignoring case and spacing; one containing the other's slug."""
    name = _line(name).strip("\"'`")
    if not name:
        return []
    low, slug = name.lower(), _slug(name)
    slug_md = _slug(re.sub(r"\.md$", "", name, flags=re.I))
    tiers: List[Callable[[Dict[str, Any]], bool]] = [
        lambda p: low in (p["id"].lower(), str(p.get("plan_id") or "").lower()),
        lambda p: name in (p.get("name"), p.get("title")),
        lambda p: low in (str(p.get("name") or "").lower(), str(p.get("title") or "").lower())
        or slug_md in (_slug(re.sub(r"\.md$", "", str(p.get("name") or ""), flags=re.I)), _slug(p.get("title") or "")),
        lambda p: bool(slug) and (slug in _slug(p.get("name") or "") or slug in _slug(p.get("title") or "")),
    ]
    for tier in tiers:
        found = [p for p in plans if tier(p)]
        if found:
            return found
    return []


async def find_plan_by_name(store: Any, user_id: str, name: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """``(plan, "")`` for the plan to run, or ``(None, why)``. Among the matches of the best
    tier the most recent runnable plan wins; with none runnable the most recent match is
    returned with a reason so the caller can say what its status is."""
    plans = await list_plans(store, user_id)
    found = match_plans(plans, name)
    if not found:
        try:  # the id of an older version (or of a proposed edit) names the plan too
            head = await _resolve(store, user_id, _line(name).strip("\"'`"))
            found = [plan_view(head)]
        except PlanError:
            return None, "none"
    runnable = [p for p in found if p["status"] in RUNNABLE]
    return (runnable[0] if runnable else found[0]), ""


def todo_lines(plan: Dict[str, Any]) -> List[Dict[str, str]]:
    """The ``write_todos`` list that carries a plan's remaining steps: not completed or
    skipped; the first is in_progress unless a step already is."""
    left = [s for s in plan["steps"] if s["status"] not in FINISHED_STEP]
    todos = [{"content": s["text"], "status": s["status"]} for s in left]
    if todos and not any(t["status"] == "in_progress" for t in todos):
        todos[0]["status"] = "in_progress"
    return todos
