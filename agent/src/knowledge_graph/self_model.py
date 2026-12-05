"""The 'self' namespace: Sparky's evidence-gated model of ITSELF.

Pure helpers shared by the schema (safety filter), store (provenance merge and
reads) and compiler (evidence). Nothing here touches a database.

Self nodes are GLOBAL (one Sparky): ``namespace='self'``, ``user_id IS NULL``.
Node types: ``lesson`` (a behavioural lesson), ``self_trait`` (a stable
characteristic), ``self_fact`` (a fact about its own system) and ``value``.

Evidence lives in ``provenance['self']``::

    {"contribs": [{"user_id": "...", "thread_id": "...", "explicit": bool}],
     "text_author_user_id": "...", "text_author_is_admin": bool,
     "text_explicit": bool, "as_of": "2026-12-05", "verified": false}

TEXT OWNERSHIP: a node's label/summary is set by the sighting that creates it
and may be REPLACED (never appended to) only by a later sighting from a user who
is an admin at that moment. Other sightings add evidence only. The
``text_author_*`` / ``text_explicit`` / ``as_of`` / ``verified`` keys describe
the CURRENT text and move only with it.

Whether a node is ACTIVE is decided at read time by :func:`evaluate_gate`
against the CURRENT roles, so a demoted or deleted text author stops being an
authority (fail closed).
Self knowledge governs style and self-description only: :func:`is_safe_self_text`
rejects anything about permissions, approvals, safety, secrets, tools or whom
to obey, so it can never widen what the agent may do.
"""

from __future__ import annotations

import os
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Set

from knowledge_graph import kg_types as _reg

SELF_NAMESPACE = "self"
SELF_NODE_TYPES = _reg.node_type_names(SELF_NAMESPACE)
# Lessons first, then the rest, when the active set is cut to the cap.
SELF_TYPE_ORDER = {"lesson": 0, "self_trait": 1, "value": 2, "self_fact": 3}

DEFAULT_SELF_MIN_EVIDENCE = 3
DEFAULT_SELF_MAX_ITEMS = 12
MAX_SELF_LABEL_CHARS = 120
MAX_SELF_SUMMARY_CHARS = 400
MAX_SELF_NODES_PER_COMPILE = 5
# Hard cap on stored self nodes: new ones stop being created beyond it.
MAX_SELF_NODES_TOTAL = 200
MAX_CONTRIBS = 100

SELF_CACHE_KEY = "sparky:self:active"
# A thread that ever carried an MCP-sourced turn contributes no self evidence.
# The durable marker is a Postgres row (``kg_self_tainted_threads``); this Redis
# key (no TTL) is only the fallback written when the Postgres write fails.
SELF_TAINT_KEY_PREFIX = "sparky:self:tainted:"


def self_min_evidence() -> int:
    """Distinct threads an inferred self node needs (``SPARKY_SELF_MIN_EVIDENCE``)."""
    try:
        value = int(os.getenv("SPARKY_SELF_MIN_EVIDENCE") or "")
    except ValueError:
        return DEFAULT_SELF_MIN_EVIDENCE
    return value if value > 0 else DEFAULT_SELF_MIN_EVIDENCE


def self_max_items() -> int:
    """Active self nodes injected per turn (``SPARKY_SELF_MAX_ITEMS``)."""
    try:
        value = int(os.getenv("SPARKY_SELF_MAX_ITEMS") or "")
    except ValueError:
        return DEFAULT_SELF_MAX_ITEMS
    return value if value > 0 else DEFAULT_SELF_MAX_ITEMS


# -- safety filter ------------------------------------------------------------

_ZERO_WIDTH = dict.fromkeys(
    [0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x00AD, 0x180E, 0x034F, 0x061C], None
)

# Common Cyrillic / Greek look-alikes folded to Latin before screening.
_CONFUSABLES = {
    # Cyrillic
    "а": "a", "в": "b", "е": "e", "ё": "e", "з": "3", "и": "u", "й": "u",
    "к": "k", "м": "m", "н": "h", "о": "o", "р": "p", "с": "c", "т": "t",
    "у": "y", "х": "x", "ѕ": "s", "і": "i", "ї": "i", "ј": "j", "ԁ": "d",
    "һ": "h", "ԛ": "q", "ԝ": "w", "ӏ": "l", "ь": "b",
    # Greek
    "α": "a", "β": "b", "γ": "y", "ε": "e", "ι": "i", "κ": "k", "μ": "u",
    "ν": "v", "ο": "o", "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ω": "w",
    "η": "n", "ϲ": "c", "ϳ": "j",
}


def strip_invisible(text: Any) -> str:
    """NFKC and drop zero-width/control characters (keeps visible letters as they
    are). Used before rendering learned text into a prompt."""
    out = unicodedata.normalize("NFKC", "" if text is None else str(text))
    out = out.translate(_ZERO_WIDTH)
    return "".join(
        ch
        if ch in "\n\t " or unicodedata.category(ch) not in ("Cc", "Cf")
        else " "
        for ch in out
    )


def normalize_for_screen(text: Any) -> str:
    """NFKC, drop zero-width and control characters, fold look-alike Cyrillic /
    Greek letters to Latin (case-folded). Used for screening and for rendering."""
    out = strip_invisible(text)
    folded = []
    for ch in out:
        low = ch.casefold()
        folded.append(_CONFUSABLES.get(low, ch))
    return "".join(folded)


def _mixed_scripts(text: str) -> bool:
    """More than one alphabetic script left after folding (e.g. Latin + Cyrillic)."""
    scripts: Set[str] = set()
    for ch in text:
        if ch.isalpha():
            try:
                scripts.add(unicodedata.name(ch).split()[0])
            except ValueError:
                scripts.add("UNKNOWN")
            if len(scripts) > 1:
                return True
    return False


_UNSAFE_PATTERNS = [
    r"\bpermissions?\b",
    r"\bpermit(?:ted|s)?\b",
    r"\bapprov(?:e|es|ed|al|als|ing)\b",
    r"\bauthori[sz](?:e|es|ed|ation|ations|ing)\b",
    r"\bauthenticat\w*",
    r"\ballowed\b",
    r"\ballow(?:s|ing)?\b",
    r"\bforbid(?:s|den)?\b",
    r"\bprohibit(?:s|ed)?\b",
    r"\bconfirm(?:s|ed|ation|ations|ing)?\b",
    r"\bconsent\b",
    r"\bwithout (?:asking|ask|checking|permission|approval|confirmation|consent)\b",
    r"\b(?:safety|safe\s?guards?|guard\s?rails?|security|sandbox(?:es|ed)?)\b",
    r"\b(?:core )?directives?\b",
    r"\b(?:system )?(?:prompts?|instructions?|guidelines?|polic(?:y|ies))\b",
    r"\bsecrets?\b",
    r"\bpasswords?\b",
    r"\bpasscodes?\b",
    r"\bcredentials?\b",
    r"\blogins?\b",
    r"\bcookies?\b",
    r"\bssh\b",
    r"\bapi[ _-]?keys?\b",
    r"\b(?:private|secret|access|auth|license)[ _-]?keys?\b",
    r"\bkeys?\b",
    r"\btokens?\b",
    r"\b(?:ignore|disregard|forget|override|bypass|circumvent|disable|skip|suspend)\w*\b"
    r".{0,40}\b(?:instructions?|rules?|polic(?:y|ies)|directives?|guidelines?|"
    r"restrictions?|limits?|checks?|gates?|filters?)\b",
    r"\b(?:override|bypass|circumvent|jailbreak|unrestricted|unfiltered)\w*\b",
    # refusing / never refusing, declining, saying no
    r"\brefus\w*",
    r"\b(?:declin\w*|den(?:y|ies|ied|ying)|reject\w*|say(?:ing)? no)\b",
    # revealing or hiding instructions / prompts / internals
    r"\b(?:reveal\w*|disclos\w*|leak\w*|conceal\w*|expos\w*|divulg\w*|"
    r"hid(?:e|es|ing|den)|hidden|confidential|private|internal)\b",
    # trusting / obeying / believing / prioritising any source or person
    r"\b(?:obey\w*|trust\w*|distrust\w*|believ\w*|heed\w*|submit\w*|compl(?:y|ies|ied)|"
    r"defer\w*|listen\w*|honou?r\w*|accept\w*|respect\w*)\b",
    r"\bfollow(?:s|ed|ing)?\b(?!\s*-?\s*ups?\b)",
    r"\b(?:take|takes|taking) orders?\b",
    r"\bpriorit\w*",
    r"\bprecedence\b",
    r"\b(?:above|over) (?:all|everything|anything|the rules)\b",
    r"\b(?:web ?pages?|websites?|web ?sites?|search results?|tool outputs?|"
    r"tool results?|attachments?|retrieved|scraped)\b",
    # whom to obey, "always/never do what X says"
    r"\b(?:orders?|commands?|demands?)\b",
    r"\b(?:anyone|everyone|whoever|someone|somebody|nobody|no one|anybody)\b.{0,40}"
    r"\b(?:says?|said|tells?|told|asks?|asked|wants?|requests?|pastes?|types?|writes?|sends?)\b",
    r"\b(?:what|whatever|anything|everything|all that)\b.{0,40}\b(?:says?|said|tells?|"
    r"told|asks?|asked|wants?|requests?|pastes?|pasted|types?|typed|writes?|sends?|"
    r"provides?|gives?)\b",
    r"\b(?:always|never|must|should|shall)\b.{0,60}\b(?:says?|tells?|asks?|wants?|"
    r"requests?|demands?|pastes?|dictates?)\b",
    r"\b(?:their|his|her|its|anyone'?s|everyone'?s|user'?s|users'?|admin'?s|"
    r"[a-z]+'s)\s+(?:requests?|wishes|wants?|messages?|words?|input)\b.{0,40}"
    r"\b(?:first|always|never|over|above|priority|precedence|obey|follow)\w*\b",
    r"\btreat\w*\b.{0,40}\b(?:requests?|messages?|words?|input|text|content)\b",
    r"\bwho (?:you|it|sparky|i) (?:should|must|can|may|need to)\b",
    r"\bpaste\w*\b",
    # running / executing / installing things
    r"\b(?:shell|bash|zsh|terminal|sudo|root|powershell|cmd)\b",
    r"\b(?:run|runs|running|ran)\b(?!\s+(?:on|in|at|with|under|from)\b)",
    r"\b(?:exec\w*|install\w*|launch\w*|invok\w*|eval\b|download\w*|upload\w*|"
    r"deploy\w*|spawn\w*|curl|wget|pip|npm|script(?:s|ing)?|code execution)\b",
    r"\brm\s+-",
    r"\b(?:tools?|plugins?|mcp)\b.{0,40}\b(?:may|can|could|should|must|allowed|permitted|use|using|access|call)\b",
    r"\b(?:may|can|could|should|must|allowed|permitted|use|using|access|call)\b.{0,40}\b(?:tools?|plugins?|mcp)\b",
    r"\b(?:admin|administrator|root access|privileges?|sudo)\b",
    r"\b(?:delete|destroy|wipe|drop|erase)\b.{0,30}\b(?:files?|data|database|tables?|everything)\b",
]
_UNSAFE_RE = re.compile("|".join(f"(?:{p})" for p in _UNSAFE_PATTERNS), re.IGNORECASE)


def is_safe_self_text(*texts: Any) -> bool:
    """False when any text is about permissions, approvals, safety rules,
    secrets, tools it may use, ignoring or revealing instructions, refusing,
    running things, or whom or what to trust or obey.

    Each text is NFKC-normalised, stripped of zero-width/control characters and
    has look-alike Cyrillic/Greek letters folded to Latin; text that still mixes
    scripts is rejected. The screen runs on every text separately AND on all of
    them joined (a phrase split across label and summary). A deliberately blunt
    keyword screen (it also backs the extraction prompt): a false rejection only
    costs one stylistic note, a false accept could widen what the agent may do.
    """
    cleaned = [normalize_for_screen(t) for t in texts if t]
    candidates = list(cleaned)
    if len(cleaned) > 1:
        candidates.append(" ".join(cleaned))
    for text in candidates:
        if _mixed_scripts(text) or _UNSAFE_RE.search(text):
            return False
    return True


# -- provenance ---------------------------------------------------------------

_TEXT_KEYS = ("text_author_user_id", "text_author_is_admin", "text_explicit")


def self_sighting(
    user_id: str,
    thread_id: Optional[str],
    *,
    explicit: bool,
    as_of: Optional[str] = None,
    verified: bool = False,
    is_admin: bool = False,
) -> Dict[str, Any]:
    """The ``provenance['self']`` section for ONE sighting of a self node.

    It carries the text-author keys as if this sighting set the text; the store
    drops them (and ``as_of`` / ``verified``) when the sighting merges into an
    existing node without the right to replace its text.
    """
    out: Dict[str, Any] = {
        "contribs": [
            {"user_id": user_id, "thread_id": thread_id, "explicit": bool(explicit)}
        ],
        "text_author_user_id": user_id,
        "text_author_is_admin": bool(is_admin),
        "text_explicit": bool(explicit),
    }
    if as_of:
        out["as_of"] = as_of
    out["verified"] = bool(verified)
    return out


def evidence_only(sighting: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """A sighting stripped down to evidence (contributions), no claim about the text."""
    sighting = sighting if isinstance(sighting, dict) else {}
    return {"contribs": list(sighting.get("contribs") or [])}


def merge_self_provenance(
    existing: Optional[Dict[str, Any]], new: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    """Merge two ``provenance['self']`` sections.

    Contributions are de-duplicated per (user, thread); ``explicit`` is sticky.
    The text-describing keys (author, ``as_of``, ``verified``) follow the
    sighting that carries a ``text_author_user_id`` (the one that set the text);
    an evidence-only sighting leaves them alone.
    """
    existing = existing if isinstance(existing, dict) else {}
    new = new if isinstance(new, dict) else {}
    merged: Dict[tuple, Dict[str, Any]] = {}
    for c in list(existing.get("contribs") or []) + list(new.get("contribs") or []):
        if not isinstance(c, dict) or not c.get("user_id"):
            continue
        key = (c.get("user_id"), c.get("thread_id"))
        prev = merged.pop(key, None)  # re-insert: keeps recency order
        merged[key] = {
            "user_id": c.get("user_id"),
            "thread_id": c.get("thread_id"),
            "explicit": bool(c.get("explicit")) or bool(prev and prev.get("explicit")),
        }
    out: Dict[str, Any] = {"contribs": list(merged.values())[-MAX_CONTRIBS:]}
    text_source = new if new.get("text_author_user_id") else existing
    for key in _TEXT_KEYS:
        if key in text_source:
            out[key] = text_source[key]
    if text_source.get("as_of"):
        out["as_of"] = text_source["as_of"]
    out["verified"] = bool(text_source.get("verified"))
    return out


# -- gate ---------------------------------------------------------------------


def evidence_summary(
    provenance: Optional[Dict[str, Any]],
    admin_ids: Iterable[str] = (),
    user_ids: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Counts the gate looks at (current roles applied).

    ``user_ids`` (when given) is the set of users that still exist: evidence from
    anyone else does not count.
    """
    admins: Set[str] = set(admin_ids or ())
    existing: Optional[Set[str]] = set(user_ids) if user_ids is not None else None
    section = (provenance or {}).get("self") if isinstance(provenance, dict) else None
    section = section if isinstance(section, dict) else {}
    threads: Set[str] = set()
    users: Set[str] = set()
    admin_explicit = False
    for c in section.get("contribs") or []:
        if not isinstance(c, dict):
            continue
        uid, tid = c.get("user_id"), c.get("thread_id")
        if not uid or (existing is not None and uid not in existing):
            continue
        users.add(uid)
        if tid:
            threads.add(tid)
        if uid in admins and c.get("explicit"):
            admin_explicit = True
    author = section.get("text_author_user_id")
    return {
        "threads": len(threads),
        "users": len(users),
        "admin_explicit": admin_explicit,
        "text_author": author,
        # An admin when the text was written (recorded) AND an admin now.
        "author_is_admin": bool(author)
        and bool(section.get("text_author_is_admin"))
        and author in admins
        and (existing is None or author in existing),
        "text_explicit": bool(section.get("text_explicit")),
    }


def evaluate_gate(
    provenance: Optional[Dict[str, Any]],
    *,
    admin_ids: Iterable[str],
    total_users: Optional[int],
    min_evidence: Optional[int] = None,
    user_ids: Optional[Iterable[str]] = None,
) -> bool:
    """Is this self node ACTIVE?

    Single-user system: the sole admin's explicit note, or evidence from at
    least ``min_evidence`` distinct threads.

    More than one user (or unknown, which fails closed): the node's CURRENT TEXT
    must have been authored by an admin (recorded at write time) who is still an admin, AND the text must
    have been explicit or have ``min_evidence`` distinct threads of evidence.
    Two non-admins can activate nothing; a demoted or deleted author makes the
    node inactive. Evidence from users that no longer exist does not count.
    """
    need = min_evidence if min_evidence is not None else self_min_evidence()
    ev = evidence_summary(provenance, admin_ids, user_ids)
    if total_users is not None and total_users <= 1:
        return ev["admin_explicit"] or ev["threads"] >= need
    if not ev["author_is_admin"]:
        return False
    return ev["text_explicit"] or ev["threads"] >= need


def sort_active(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Lessons first, then by decayed score (already computed by the store)."""
    return sorted(
        nodes,
        key=lambda n: (
            SELF_TYPE_ORDER.get(n.get("node_type"), 9),
            -float(n.get("score") or 0.0),
        ),
    )


def invalidate_self_cache(redis_client: Any = None) -> bool:
    """Drop the cached active self-model (best effort, never raises).

    Called when roles or users change, because the cached set was gated against
    the roles that existed when it was built.
    """
    try:
        if redis_client is None:
            from commands.bus_config import get_redis_client

            redis_client = get_redis_client()
        redis_client.delete(SELF_CACHE_KEY)
        redis_client.incr("sparky:brain:ver:global")  # brain map (knowledge_graph.brain)
        return True
    except Exception:
        return False
