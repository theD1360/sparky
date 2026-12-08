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

A draft is a generated, unreviewed document: not searched or cited, and deleted with the chat
that wrote it. Approving it sets ``reviewed = true`` (the existing rule for documents Sparky
wrote). Everything here is scoped by ``user_id``; a plan that is not the caller's is "not found".
Plan text is model output and untrusted: it is shown through the safe Markdown component and
quoted as data when a plan is run.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from knowledge_graph import documents as _documents

logger = logging.getLogger(__name__)

PLANS_COLLECTION = "Plans"
KIND_PLAN = "plan"

DRAFT, APPROVED, IN_PROGRESS, DONE, ABANDONED = (
    "draft", "approved", "in_progress", "done", "abandoned",
)
PLAN_STATUSES = (DRAFT, APPROVED, IN_PROGRESS, DONE, ABANDONED)
RUNNABLE = (APPROVED, IN_PROGRESS)
STEP_STATUSES = ("pending", "in_progress", "completed", "skipped")
FINISHED_STEP = ("completed", "skipped")

MAX_STEPS = 50
MAX_STEP_CHARS = 300
MAX_GOAL_CHARS = 2000
MAX_SECTION_CHARS = 6000
MAX_CHATS_KEPT = 20


class PlanError(Exception):
    """A plan operation that cannot be done; ``str(e)`` is safe to show the user."""


class PlanNotFound(PlanError):
    pass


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
    for raw in steps:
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
    return {"title": title, "goal": goal, "steps": cleaned, **sections}, None


def render_plan_markdown(fields: Dict[str, Any]) -> str:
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
            colls = await store.list_collections(user_id)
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
                "chats": [], "created_at": _now(),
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
        f"then run it with /execute_plan {result.filename}."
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
        "status": row.get("plan_status") if row.get("plan_status") in PLAN_STATUSES else DRAFT,
        "reviewed": bool(row.get("reviewed")),
        "collection_id": row.get("collection_id") or None,
        "created_at": row.get("uploaded_at"),
        "chat_id": row.get("chat_id"),
        "active_chat_id": row.get("active_chat_id") or None,
        "steps": steps,
        "step_counts": {"total": len(steps), **counts},
    }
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


# -- state changes ------------------------------------------------------------------------


async def _change(store: Any, user_id: str, plan_id: Any, fn: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]) -> None:
    try:
        parsed = plan_id if isinstance(plan_id, uuid.UUID) else uuid.UUID(str(plan_id))
    except ValueError:
        raise PlanNotFound("Plan not found")
    prov = await store.update_document_provenance(user_id, parsed, fn, kind=KIND_PLAN)
    if prov is None:
        raise PlanNotFound("Plan not found")


async def approve_plan(store: Any, user_id: str, plan_id: Any) -> Dict[str, Any]:
    """draft -> approved, and the document becomes reviewed (a source). Approving an
    approved plan changes nothing; an abandoned or finished one cannot be approved again."""
    row = await _get_plan_row(store, user_id, plan_id)
    status = plan_view(row)["status"]
    if status == DRAFT:
        def fn(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            if prov.get("plan_status") not in (DRAFT, None):
                return None
            return {"plan_status": APPROVED, "approved_at": _now()}

        await _change(store, user_id, plan_id, fn)
        await store.set_document_reviewed(user_id, row["id"], True)
    elif status not in (APPROVED, IN_PROGRESS):
        raise PlanError(f"A plan that is {status.replace('_', ' ')} cannot be approved")
    return await get_plan(store, user_id, plan_id)


async def abandon_plan(store: Any, user_id: str, plan_id: Any) -> Dict[str, Any]:
    """Stop a plan the user no longer wants (any status but done). Keeps it, labelled."""
    row = await _get_plan_row(store, user_id, plan_id)
    status = plan_view(row)["status"]
    if status == DONE:
        raise PlanError("A finished plan cannot be abandoned")
    if status != ABANDONED:
        def fn(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            return {
                "plan_status": ABANDONED, "abandoned_at": _now(),
                "chats": _close_chats(prov), "active_chat_id": None,
            }

        await _change(store, user_id, plan_id, fn)
    return await get_plan(store, user_id, plan_id)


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


async def start_plan(store: Any, user_id: str, plan_id: Any, chat_id: str) -> Dict[str, Any]:
    """Run an approved (or in-progress) plan in ``chat_id``: it becomes the plan's one
    active chat (a chat that had it before is noted as moved) and the plan is in_progress.
    A chat runs one plan at a time: a different plan active in this chat is released
    (its chat link cleared, its steps and status kept). Raises ``PlanError`` for a draft,
    an abandoned or a finished plan."""
    chat_id = str(chat_id).split(":task:", 1)[0]
    row = await _get_plan_row(store, user_id, plan_id)
    status = plan_view(row)["status"]
    if status == DRAFT:
        raise PlanError("This plan is a draft. Approve it first.")
    if status not in RUNNABLE:
        raise PlanError(f"This plan is {status.replace('_', ' ')}; only an approved plan can run.")

    # one plan per chat: release another plan that is active in this chat
    other = await store.find_plan_for_chat(user_id, chat_id)
    if other is not None and str(other) != str(row["id"]):
        await _change(
            store, user_id, other,
            lambda prov: {"chats": _close_chats(prov, "replaced by another plan"), "active_chat_id": None},
        )

    def fn(prov: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if prov.get("plan_status") not in RUNNABLE:
            raise PlanError("This plan can no longer be run.")
        chats = _close_chats(prov, "moved to another chat") if prov.get("active_chat_id") != chat_id else [
            dict(c) for c in (_as_json(prov.get("chats")) or []) if isinstance(c, dict)
        ]
        if prov.get("active_chat_id") != chat_id:
            chats.append({"chat_id": chat_id, "started_at": _now(), "ended_at": None, "note": ""})
        return {
            "plan_status": IN_PROGRESS, "active_chat_id": chat_id,
            "chats": chats[-MAX_CHATS_KEPT:],
        }

    await _change(store, user_id, plan_id, fn)
    return await get_plan(store, user_id, plan_id)


# -- todo sync ----------------------------------------------------------------------------

_ID_PREFIX = re.compile(r"^\s*(?:\[(s\d+)\]|(s\d+)\s*[:.)])\s*\S", re.DOTALL)
TODO_STATUS = {"pending": "pending", "in_progress": "in_progress", "completed": "completed"}


def match_todos(steps: List[Dict[str, Any]], todos: Any) -> Dict[str, str]:
    """step id -> new status for the todos of a ``write_todos`` call that match a step by
    exact text (whitespace-normalised) or by a leading step id (``[s2] ...``). A todo that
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
        step = next((s for s in steps if s["id"] not in taken and _line(s["text"]) == content), None)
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
        lambda p: p["id"].lower() == low,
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
