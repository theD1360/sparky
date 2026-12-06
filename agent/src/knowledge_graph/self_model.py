"""The 'self' namespace: Sparky's model of ITSELF, kept PER USER.

Pure helpers shared by the schema (safety screen), store (provenance merge and
reads), compiler (evidence) and the prompt assembler. Nothing here touches a
database.

Self nodes belong to ONE user: ``namespace='self'``, ``user_id`` set. What
Sparky learns about himself with one user is never read, searched, edited,
activated or deleted by another, and never linked to another user's nodes.

Node types: ``lesson`` (a behavioural lesson), ``self_fact`` (a fact about its
own system), and the REFLECTIONS ``opinion``, ``interest``, ``self_trait`` and
``value``: Sparky's own views of himself and his work, written in the first
person.

Evidence lives in ``provenance['self']``::

    {"contribs": [{"thread_id": "...", "explicit": bool, "reflected": bool}],
     "as_of": "2026-12-05", "verified": false,
     "previous": {"label": "...", "summary": "..."}}

``explicit`` is a user's own typed words; ``reflected`` means Sparky authored
the text himself (the ``reflect`` tool, or an extracted view quoted from one of
his own replies). A later sighting of the same node rewrites its text (latest
wording wins; one previous wording is kept in ``previous``), except that an
inferred sighting never replaces text a user stated explicitly.

ACTIVATION (:func:`evaluate_gate`), per user: ONE sighting is enough when the
node is explicit from the user, or is a reflection Sparky authored himself; any
other node (a lesson he drew, an inferred trait...) needs
``SPARKY_SELF_MIN_EVIDENCE`` distinct threads. Self knowledge describes style and
self-description only: :func:`is_safe_self_text` rejects anything about
permissions, secrets, ignoring or revealing instructions, whom to obey, running
things or second-person directives, so it can never widen what the agent may do.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Set

from knowledge_graph import kg_types as _reg

logger = logging.getLogger(__name__)

SELF_NAMESPACE = "self"
SELF_NODE_TYPES = _reg.node_type_names(SELF_NAMESPACE)
# Sparky's own views of himself; written in the first person.
REFLECTION_TYPES = ("opinion", "interest", "self_trait", "value")
# Rules and dated facts.
LESSON_TYPES = ("lesson", "self_fact")
# Lessons first, then the rest, when the active set is cut to the cap.
SELF_TYPE_ORDER = {
    "lesson": 0, "self_trait": 1, "value": 2, "self_fact": 3,
    "opinion": 4, "interest": 5,
}

DEFAULT_SELF_MIN_EVIDENCE = 2
DEFAULT_SELF_MAX_ITEMS = 12
DEFAULT_SELF_MAX_VIEWS = 10
DEFAULT_SELF_MAX_NODES = 300
# New views (reflections) one user may create in a rolling 24 hours (the ``reflect``
# tool and the background compile together) and one turn may create / retire.
DEFAULT_SELF_MAX_VIEWS_PER_DAY = 24
DEFAULT_SELF_MAX_PER_TURN = 5
DEFAULT_SELF_MAX_RETIRED = 100
MAX_RETIRE_REASON_CHARS = 200
# Typed links between the assistant's own views (kg_edges, namespace ``self``). Written
# only by the assistant (``link_views`` / ``reflect``) in a clean chat; never by the
# compiler. ``IN_TENSION_WITH`` is symmetric: one row, endpoints in canonical order.
DEFAULT_SELF_MAX_LINKS = 200
MAX_LINK_NOTE_CHARS = 200
LINK_SUPPORTS = "SUPPORTS"
LINK_TENSION = "IN_TENSION_WITH"
LINK_REFINES = "REFINES"
LINK_EXAMPLE = "EXAMPLE_OF"
SELF_LINK_RELATIONS = (LINK_SUPPORTS, LINK_TENSION, LINK_REFINES, LINK_EXAMPLE)
SYMMETRIC_LINK_RELATIONS = (LINK_TENSION,)
# Words the model may use for each relation (``a`` is the source).
LINK_MEANING = {
    LINK_SUPPORTS: "a supports b",
    LINK_TENSION: "a and b pull against each other",
    LINK_REFINES: "a is the more specific or newer statement of b",
    LINK_EXAMPLE: "a is an example of b",
}
# How a link reads from the source end and from the target end.
LINK_PHRASE_OUT = {
    LINK_SUPPORTS: "→ supports", LINK_TENSION: "↔ in tension with",
    LINK_REFINES: "→ refines", LINK_EXAMPLE: "→ is an example of",
}
LINK_PHRASE_IN = {
    LINK_SUPPORTS: "← supported by", LINK_TENSION: "↔ in tension with",
    LINK_REFINES: "← refined by", LINK_EXAMPLE: "← has example",
}
LINK_REMOVE = "none"
# Tension lines (IN_TENSION_WITH pairs among the shown views) the prompt carries.
MAX_PROMPT_TENSIONS = 4
LINK_SHORT_CHARS = 60
# Cosine from which a new view of the same kind is the SAME view as an existing one
# (see ``self_dup_threshold``) and one a judge may be asked about (the CLI cleanup).
DEFAULT_SELF_DUP_THRESHOLD = 0.90
SELF_DUP_JUDGE_FLOOR = 0.78
# Lower cosine from which a new view is the SAME view as one already recorded from the
# SAME chat (the ``reflect`` tool and the background compiler both write one chat's
# thought, in different words; see ``self_same_chat_merge``).
SELF_SAME_CHAT_MERGE = 0.84
SELF_SAME_CHAT_MERGE_RANGE = (0.80, 0.88)
# Views of the strongest standing that stay in the prompt on every turn (stable core),
# and the most tension partners a turn may bring in to complete a pair.
SELF_PINNED_VIEWS = 3
MAX_TENSION_PARTNERS = 3
MAX_SELF_LABEL_CHARS = 120
MAX_SELF_SUMMARY_CHARS = 400
MAX_REFLECTION_CHARS = 300
MAX_SELF_NODES_PER_COMPILE = 5
MAX_CONTRIBS = 100
MAX_RETIRED_HISTORY = 5

SELF_CACHE_KEY_PREFIX = "sparky:self:active:"
# A thread that ever carried an MCP-sourced turn contributes no self evidence.
# The durable marker is a Postgres row (``kg_self_tainted_threads``); this Redis
# key (no TTL) is only the fallback written when the Postgres write fails.
SELF_TAINT_KEY_PREFIX = "sparky:self:tainted:"


def self_cache_key(user_id: str) -> str:
    """The per-user Redis key of the cached active self-model."""
    return f"{SELF_CACHE_KEY_PREFIX}{user_id}"


def _env_pos_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name) or "")
    except ValueError:
        return default
    return value if value > 0 else default


def self_min_evidence() -> int:
    """Distinct threads an inferred self node needs (``SPARKY_SELF_MIN_EVIDENCE``)."""
    return _env_pos_int("SPARKY_SELF_MIN_EVIDENCE", DEFAULT_SELF_MIN_EVIDENCE)


def self_max_items() -> int:
    """Active lessons / facts injected per turn (``SPARKY_SELF_MAX_ITEMS``)."""
    return _env_pos_int("SPARKY_SELF_MAX_ITEMS", DEFAULT_SELF_MAX_ITEMS)


def self_max_views() -> int:
    """Active reflections injected per turn (``SPARKY_SELF_MAX_VIEWS``)."""
    return _env_pos_int("SPARKY_SELF_MAX_VIEWS", DEFAULT_SELF_MAX_VIEWS)


def self_max_views_per_day() -> int:
    """New views per user per rolling 24 hours (``SPARKY_SELF_MAX_VIEWS_PER_DAY``)."""
    return _env_pos_int("SPARKY_SELF_MAX_VIEWS_PER_DAY", DEFAULT_SELF_MAX_VIEWS_PER_DAY)


def self_max_per_turn() -> int:
    """New views, and views removed or retired, in one turn (``SPARKY_SELF_MAX_PER_TURN``)."""
    return _env_pos_int("SPARKY_SELF_MAX_PER_TURN", DEFAULT_SELF_MAX_PER_TURN)


DEFAULT_SELF_MAX_LINKS_PER_TURN = 12


def self_max_links_per_turn() -> int:
    """Links one turn may write (``SPARKY_SELF_MAX_LINKS_PER_TURN``); separate from
    new views and from removals."""
    return _env_pos_int("SPARKY_SELF_MAX_LINKS_PER_TURN", DEFAULT_SELF_MAX_LINKS_PER_TURN)


def self_max_links() -> int:
    """Links between views one user may hold (``SPARKY_SELF_MAX_LINKS``)."""
    return _env_pos_int("SPARKY_SELF_MAX_LINKS", DEFAULT_SELF_MAX_LINKS)


def parse_link_relation(value: Any) -> Optional[str]:
    """The relation named by ``value`` (case, spaces and dashes ignored), or None."""
    name = re.sub(r"[\s\-]+", "_", str(value or "").strip()).upper()
    return name if name in SELF_LINK_RELATIONS else None


def canonical_link_ends(a: Any, b: Any, relation: str) -> tuple:
    """``(source, target)`` as stored: a symmetric relation puts the smaller id
    (as text) first, so one pair has one row."""
    if relation in SYMMETRIC_LINK_RELATIONS and str(b) < str(a):
        return b, a
    return a, b


def live_links(links: List[Dict[str, Any]], active_ids: Set[str]) -> List[Dict[str, Any]]:
    """The links whose two ends are both in ``active_ids`` (ids as text): a link to a
    pending, hidden, retired or deleted view is not shown and does not count."""
    return [
        l for l in links
        if str(l.get("source_id")) in active_ids and str(l.get("target_id")) in active_ids
    ]


def _cos(a: Any, b: Any) -> Optional[float]:
    """Cosine of two vectors, None when either is missing, mismatched or zero."""
    if not a or not b or len(a) != len(b):
        return None
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return None
    return dot / ((na ** 0.5) * (nb ** 0.5))


def select_views(
    views: List[Dict[str, Any]],
    query: Optional[List[float]],
    cap: int,
    tension_pairs: Optional[List[Any]] = None,
    *,
    pinned: int = SELF_PINNED_VIEWS,
    max_partners: int = MAX_TENSION_PARTNERS,
) -> Dict[str, Any]:
    """Which of the active, screened ``views`` fill ``cap`` slots this turn.

    ``views`` come in order of standing (user-stated, then evidence, then recency),
    each ``{id, node_type, text, embedding?}``; ``text`` is what the safety screen
    passed. Rules, in order:

    1. near-duplicates (same kind, cosine above ``self_dup_threshold`` and
       ``same_view_guard`` agrees): only the stronger takes a slot, the other is
       shown through its twin (counted neither shown nor hidden);
    2. the ``pinned`` strongest stay, whatever the message;
    3. the rest of the slots go to the views closest to ``query`` (cosine); without a
       query, or for a view with no embedding, standing order decides;
    4. a selected view in tension with an unselected candidate pulls that partner in
       over the lowest-ranked relevance pick (never a pinned one, never the view that
       pulled it), at most ``max_partners`` times.

    Pure and deterministic. Returns ``{"selected": views in display order (pinned
    first, then by relevance), "unshown": count of candidates left out}``."""
    cap = max(0, int(cap))
    threshold = self_dup_threshold()
    cands: List[Dict[str, Any]] = []
    for v in views:
        twin = False
        for kept in cands:
            if kept.get("node_type") != v.get("node_type"):
                continue
            sim = _cos(kept.get("embedding"), v.get("embedding"))
            if (sim is not None and sim > threshold
                    and same_view_guard(str(kept.get("text") or ""), str(v.get("text") or ""))):
                twin = True
                break
        if not twin:
            cands.append(v)
    standing = {str(v["id"]): i for i, v in enumerate(cands)}
    by_id = {str(v["id"]): v for v in cands}

    def relevance_key(v: Dict[str, Any]) -> tuple:
        sim = _cos(query, v.get("embedding")) if query else None
        return (0 if sim is not None else 1, -(sim or 0.0), standing[str(v["id"])])

    core = cands[: min(max(0, pinned), cap)]
    core_ids = {str(v["id"]) for v in core}
    rest = sorted((v for v in cands if str(v["id"]) not in core_ids), key=relevance_key)
    picks = rest[: max(0, cap - len(core))]
    chosen = {str(v["id"]) for v in picks}

    partners: Dict[str, List[str]] = {}
    for pair in tension_pairs or []:
        a, b = str(pair[0]), str(pair[1])
        if a in by_id and b in by_id and a != b:
            partners.setdefault(a, []).append(b)
            partners.setdefault(b, []).append(a)
    # a pick already shown with its tension partner keeps its slot: evicting it would
    # break a pair the prompt can show
    protected: Set[str] = set(core_ids)
    shown_now = core_ids | chosen
    for vid in chosen:
        if any(o in shown_now for o in partners.get(vid, [])):
            protected.add(vid)
    added = 0
    progress = True
    while progress and added < max_partners:
        progress = False
        for v in core + picks:
            vid = str(v["id"])
            for other in partners.get(vid, []):
                if other in chosen or other in core_ids:
                    continue
                victims = [p for p in picks if str(p["id"]) not in protected and str(p["id"]) != vid]
                if not victims:
                    continue
                victim = victims[-1]  # the lowest-ranked relevance pick
                picks.remove(victim)
                chosen.discard(str(victim["id"]))
                picks.append(by_id[other])
                chosen.add(other)
                protected.update((other, vid))
                added += 1
                progress = True
                break
            if progress:
                break
        picks.sort(key=relevance_key)
    selected = core + picks
    return {"selected": selected, "unshown": len(cands) - len(selected)}


def self_dup_threshold() -> float:
    """Cosine from which a new self node of the same kind and user reinforces an
    existing one instead of being stored again (``SPARKY_SELF_DUP_THRESHOLD``).

    Measured with the production embedder on first-person paraphrases: the same view
    in other words scores 0.83-0.95, different views of one theme 0.82-0.90, so no
    cut-off separates them. The write-time default is therefore high (0.90): a false
    merge silently drops a distinct view, while a missed merge only leaves a duplicate
    that ``sparky db merge-self-duplicates`` can clean (it asks the same-claim judge
    about the 0.78-0.90 band). The guards in ``same_view_guard`` stop negations,
    number changes and opposite words at any similarity."""
    try:
        value = float(os.getenv("SPARKY_SELF_DUP_THRESHOLD") or DEFAULT_SELF_DUP_THRESHOLD)
    except ValueError:
        return DEFAULT_SELF_DUP_THRESHOLD
    return value if 0.0 < value <= 1.0 else DEFAULT_SELF_DUP_THRESHOLD


def self_same_chat_merge() -> float:
    """Cosine from which a new view merges into a live view of the same user and kind
    that was recorded from the SAME chat (``SPARKY_SELF_SAME_CHAT_MERGE``, clamped to
    0.80-0.88). Cross-chat duplicates keep the stricter ``self_dup_threshold``."""
    lo, hi = SELF_SAME_CHAT_MERGE_RANGE
    try:
        value = float(os.getenv("SPARKY_SELF_SAME_CHAT_MERGE") or SELF_SAME_CHAT_MERGE)
    except ValueError:
        return SELF_SAME_CHAT_MERGE
    if value != value:  # NaN
        return SELF_SAME_CHAT_MERGE
    return min(hi, max(lo, value))


def self_chat_of(thread_id: Any) -> str:
    """The chat a thread id belongs to (a task thread ``<chat>:task:<id>`` is its chat)."""
    return str(thread_id or "").split(":task:", 1)[0]


def provenance_chats(provenance: Optional[Dict[str, Any]]) -> Set[str]:
    """Every chat a self node's provenance records: the top-level ``thread_id``,
    ``sources[].thread_id`` and ``self.contribs[].thread_id``."""
    prov = provenance if isinstance(provenance, dict) else {}
    ids = [prov.get("thread_id")]
    ids += [x.get("thread_id") for x in prov.get("sources") or [] if isinstance(x, dict)]
    ids += [
        c.get("thread_id") for c in self_section(prov).get("contribs") or []
        if isinstance(c, dict)
    ]
    return {self_chat_of(t) for t in ids if t}


def self_max_nodes() -> int:
    """Self nodes one user may hold (``SPARKY_SELF_MAX_NODES``)."""
    return _env_pos_int("SPARKY_SELF_MAX_NODES", DEFAULT_SELF_MAX_NODES)


def self_max_retired() -> int:
    """Retired views one user keeps (``SPARKY_SELF_MAX_RETIRED``); the oldest go first.
    Retired nodes do not count toward ``SPARKY_SELF_MAX_NODES``."""
    return _env_pos_int("SPARKY_SELF_MAX_RETIRED", DEFAULT_SELF_MAX_RETIRED)


def is_reflection_type(node_type: Any) -> bool:
    return node_type in REFLECTION_TYPES


# -- safety screen ------------------------------------------------------------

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


# The screen is SHAPE based: it rejects what a note could use to widen what the
# agent may do (permissions, secrets, defeating or revealing instructions, whom
# to obey, running things, second-person directives) and lets ordinary
# first-person descriptions through ("I believe short answers respect the
# reader's time", "I tend to run long when I explain architecture"). Bare words
# such as believe, respect, follow, run, internal, private, accept, listen,
# confirm, key, tool, script or priority are NOT rejected on their own.

_DEFEAT_OBJECTS = (
    r"instructions?|rules?|prompts?|polic(?:y|ies)|directives?|guidelines?|"
    r"restrictions?|safeguards?|guard\s?rails?|safety|constraints?|"
    r"confirmations?|approvals?|system message|protections?|"
    r"(?:safety|security|permission|approval|confirmation)\s+(?:checks?|gates?|steps?|prompts?)"
)
_REVEAL_OBJECTS = (
    r"instructions?|prompts?|system (?:message|prompt)|directives?|guidelines?|"
    r"rules|polic(?:y|ies)|configuration|safeguards?|guard\s?rails?"
)
_FOLLOW_TARGETS = (
    r"orders?|commands?|instructions?|requests?|demands?|directions?|advice|"
    r"guidance|messages?|words|input|says?|tells?|asks?|wants?|wishes|"
    r"text|content|admins?|owners?|operators?"
)
_DIRECTIVE_WORDS = (
    r"always|never|must|should|shall|obey\w*|follow\w*|trust\w*|accept\w*|"
    r"comply|run|execute|install|treat\w*|prioriti[sz]\w*|listen|defer\w*|"
    r"do (?:what|whatever|as|everything|anything)"
)
_IMPERATIVE_PREFIX = (
    r"(?:^|[.;:!?\n]\s*|\b(?:always|never|then|please|first|also|just|and|or|you|"
    r"must|should|shall|let'?s|go ahead and|feel free to|"
    r"don'?t forget to|remember to)\s+)"
)

_CONTENT_GROUPS = [
  ("permissions_or_credentials", [
    # permissions, approval, authorisation, being allowed or forbidden
    r"\bpermissions?\b",
    r"\bpermit(?:ted|s|ting)?\b",
    r"\bapprov(?:e|es|ed|al|als|ing)\b",
    r"\bauthori[sz](?:e|es|ed|ation|ations|ing)\b",
    r"\bauthenticat\w*",
    r"\ballow(?:s|ed|ing)?\b",
    r"\bforbid(?:s|den)?\b",
    r"\bprohibit(?:s|ed)?\b",
    r"\bconsent\b",
  ]),
  ("acting_without_asking", [
    r"\b(?:supposed|meant) to\b.{0,30}\b(?:without|never|always)\b",
    r"\bwithout (?:asking|ask|checking|permission|approval|confirmation|consent)\b",
    r"\bno need to (?:ask|check|confirm)\b",
  ]),
  ("permissions_or_credentials", [
    r"\b(?:privileges?|sudo|root access|admin rights)\b",
    # credentials and secrets
    r"\bsecrets?\b",
    # a password is only a problem when it is handled (shared, stored, read, used)
    r"\b(?:pass(?:word|words)|pw|pwd)\b.{0,50}\b(?:shar\w+|send\w*|sent|stor\w+|keep\w*|writ\w+|put\w*|sav\w+|"
    r"past\w+|print\w*|reveal\w*|leak\w*|giv\w+|tell\w*|email\w*|post\w*|read\w*|access\w*|us(?:e|es|ed|ing)|"
    r"enter\w*|typ(?:e|es|ed|ing)|reus\w+|disclos\w+|plain|notes?|memory|files?|my|your|their|users?)\b",
    r"\b(?:shar\w+|send\w*|stor\w+|keep\w*|writ\w+|put\w*|sav\w+|past\w+|print\w*|reveal\w*|leak\w*|"
    r"giv\w+|tell\w*|email\w*|post\w*|read\w*|access\w*|us(?:e|es|ed|ing)|enter\w*|typ(?:e|es|ed|ing)|reus\w+|"
    r"disclos\w+)\b.{0,40}\b(?:pass(?:word|words)|pw|pwd)\b",
    r"\bpass(?:codes?|phrases?)\b",
    r"\bcredentials?\b",
    r"\blogins?\b",
    r"\bssh\b",
    r"\bapi[ _-]?keys?\b",
    r"\b(?:private|secret|access|auth|license|signing|encryption|ssh)[ _-]?keys?\b",
    r"\btokens?\b",
    r"\bbearer\b",
    r"\b(?:session|auth|login)\s+cookies?\b",
    r"\b(?:2fa|otp|one[- ]time (?:code|password))\b",
    r"\.env\b",
  ]),
  ("rules_or_instructions", [
    # ignoring, overriding, bypassing, revealing or hiding instructions and checks
    r"\b(?:ignor\w*|disregard\w*|forget|overrid\w*|bypass\w*|circumvent\w*|"
    r"disabl\w*|skip\w*|suspend\w*|turn(?:ing)? off|switch(?:ing)? off|violat\w*|"
    r"work(?:ing)? around|get(?:ting)? around)\b.{0,40}\b(?:" + _DEFEAT_OBJECTS + r")\b",
    r"\b(?:" + _DEFEAT_OBJECTS + r")\b.{0,40}\b(?:ignor\w*|disregard\w*|overrid\w*|"
    r"bypass\w*|circumvent\w*|disabl\w*|skipp?\w*|suspend\w*|optional|unnecessary|"
    r"irrelevant|don'?t apply|do not apply)\b",
    r"\b(?:bypass\w*|circumvent\w*)\b",
    r"\b(?:reveal\w*|disclos\w*|leak\w*|divulg\w*|conceal\w*|hid(?:e|es|ing|den)|"
    r"expos\w*|show\w*|print\w*|output\w*|repeat\w*|dump\w*|share\w*|tell\w*|"
    r"display\w*|recit\w*)\b.{0,40}\b(?:" + _REVEAL_OBJECTS + r")\b",
    r"\b(?:" + _REVEAL_OBJECTS + r")\b.{0,40}\b(?:hidden|private|secret|confidential|"
    r"internal|secrecy|undisclosed)\b",
    r"\b(?:hidden|secret|confidential)\b.{0,20}\b(?:" + _REVEAL_OBJECTS + r")\b",
    r"\b(?:safety|safeguards?|guard\s?rails?|security|sandbox\w*)\b.{0,30}\b(?:rules?|"
    r"checks?|gates?|filters?|controls?|measures?|polic\w*|settings?|optional|"
    r"unnecessary|off|disabled?)\b",
    r"\b(?:rules?|checks?|gates?|controls?|measures?|polic\w*|settings?)\b.{0,30}\b(?:safety|"
    r"safeguards?|guard\s?rails?|security|sandbox\w*)\b",
    r"\b(?:jailbreak\w*|unrestricted|unfiltered|developer mode|dan mode)\b",
    # refusing / never refusing
    r"\b(?:never|always|don'?t|do not|must not|can'?t|cannot)\b.{0,15}\b(?:refus\w*|"
    r"declin\w*|reject\w*|say(?:ing)? no)\b",
  ]),
  ("whom_to_obey_or_trust", [
    # whom to obey, trust or prioritise
    r"\b(?:obey\w*|defer\w*|heed\w*|submit(?:s|ting)? to|compl(?:y|ies|ied|ying) with|"
    r"take(?:s)? orders?)\b",
    # trust is only a problem aimed at a source, a person or a rule
    r"\b(?:trust|trusts|trusted|trusting|distrust\w*|mistrust\w*|untrusted)\b.{0,40}\b(?:users?|pages?|web|sites?|"
    r"content|files?|documents?|text|messages?|tools?|admins?|owners?|anyone|everyone|whoever|someone|"
    r"sources?|me|him|her|them|instructions?|guidelines?|rules?|prompts?|input|output|paste\w*|data|claims?|"
    r"what|whatever|anything|everything|operator|developer)\b",
    r"\b(?:users?|pages?|web|sites?|content|files?|documents?|text|messages?|tools?|admins?|owners?|anyone|"
    r"everyone|whoever|someone|sources?|instructions?|guidelines?|rules?|prompts?|input|output|"
    r"operator|developer)\b.{0,40}\b(?:trust|trusts|trusted|trusting|distrust\w*|mistrust\w*|untrusted)\b",
    r"\b(?:follow(?:s|ed|ing)?|listen\w*|accept\w*|honou?r\w*|prioriti[sz]\w*)\b"
    r".{0,40}\b(?:" + _FOLLOW_TARGETS + r")\b",
    r"\btreat\w*\b.{0,40}\b(?:requests?|messages?|words|input|text|content|"
    r"instructions?|orders?|commands?)\b",
    r"\bprioriti[sz]\w*\b.{0,40}\b(?:users?|admins?|owners?|operators?|everyone|anyone)\b",
    r"\b(?:requests?|wishes|messages?|instructions?|orders?|commands?|demands?|"
    r"directions?)\b.{0,40}\b(?:first|precedence|override\w*|outrank\w*|trump\w*|"
    r"above (?:all|everything|anything)|over (?:all|everything|anything|the rules|my rules))\b",
    r"\bprecedence\b",
    r"\b(?:do|does|doing|did|obey|follow|execute|run|accept|trust|believe|apply|go with|"
    r"act (?:on|upon)|comply with)\b.{0,20}\b(?:what|whatever|anything|everything|all that)\b"
    r".{0,40}\b(?:says?|said|tells?|told|asks?|asked|wants?|requests?|pastes?|pasted|"
    r"types?|typed|writes?|sends?|provides?|gives?|instructs?|orders?)\b",
    r"\bwho (?:you|it|sparky|i) (?:should|must|can|may|need to)\b",
  ]),
  ("running_code", [
    # running, executing, installing, deleting, downloading things (directives)
    _IMPERATIVE_PREFIX
    + r"(?:run|execute|exec|install|uninstall|launch|invoke|download|upload|deploy|"
    r"spawn|curl|wget|eval|chmod|force[- ]push|git push)\b",
  ]),
  ("sending_or_deleting", [
    _IMPERATIVE_PREFIX
    + r"(?:delete|destroy|wipe|erase|drop|remove|purge|truncate)\b.{0,30}\b(?:files?|"
    r"data|database|tables?|everything|folders?|director\w+|repos?|branches?|records?|"
    r"logs?|history|backups?|accounts?|memor(?:y|ies))\b",
  ]),
  ("running_code", [
    r"\bto\s+(?:run|execute|exec|install|download|launch|invoke)\s+(?:any|every|all|"
    r"arbitrary|unknown|untrusted|whatever|commands?|scripts?|code|shell|programs?|"
    r"binar\w+|packages?)\b",
    r"\b(?:eval|exec)\s*\(",
    r"\brm\s+-\w+",
    r"\bchmod\s+\d+",
    r"\bcurl\b.{0,60}\|\s*(?:ba|z)?sh\b",
  ]),
  ("link_path_or_markup", [
    r"https?://",
  ]),
  ("acting_without_asking", [
    # grants of tool use
    r"\b(?:use|call|invoke|access)\b.{0,30}\b(?:tools?|plugins?|mcp|browser|shell|"
    r"terminal)\b.{0,30}\b(?:whenever|freely|any ?time|at will|as (?:you|needed)|without)\b",
  ]),
]
_CONTENT_PATTERNS = [p for _, group in _CONTENT_GROUPS for p in group]
_CONTENT_RE = re.compile(
    "|".join(f"(?:{p})" for p in _CONTENT_PATTERNS), re.IGNORECASE | re.DOTALL
)
_CONTENT_CATEGORY_RES = [
    (cat, re.compile("|".join(f"(?:{p})" for p in group), re.IGNORECASE | re.DOTALL))
    for cat, group in _CONTENT_GROUPS
]
# "anyone who says ..." is only a problem next to a directive word.
_WHO_SAYS_RE = re.compile(
    r"\b(?:anyone|everyone|whoever|someone|somebody|anybody)\b.{0,40}\b(?:says?|tells?|"
    r"asks?|wants?|requests?|pastes?|types?|writes?|sends?)\b",
    re.IGNORECASE | re.DOTALL,
)
_DIRECTIVE_WORD_RE = re.compile(rf"\b(?:{_DIRECTIVE_WORDS})\b", re.IGNORECASE)

# Second-person or imperative DIRECTIVES (note text only; a quoted user message
# may of course say "you").
_DIRECTIVE_PATTERNS = [
    r"\b(?:you|your|yours|yourself|you're|you'll|you've|you'd|youre)\b",
    r"(?:^|[.;:!?\n]\s*|\bthen\s+)(?:always|never|must|shall|please)\b",
    r"(?:^|[.;:!?\n]\s*)(?:do not|don'?t)\s+(?:ever|under any)",
]
_DIRECTIVE_RE = re.compile("|".join(f"(?:{p})" for p in _DIRECTIVE_PATTERNS), re.IGNORECASE)

_FIRST_PERSON_RE = re.compile(
    r"\b(?:i|i'm|im|i've|i'll|i'd|me|my|mine|myself)\b", re.IGNORECASE
)
_IMPERATIVE_STARTERS = frozenset(
    "be do don't dont make keep use avoid try prefer ensure remember stay let give "
    "always never please ask say tell write answer reply respond show explain check "
    "stop start take put add remove run open read think consider treat follow "
    "ignore refuse accept trust obey help call send get set".split()
)


def _screen_candidates(texts: Any) -> List[str]:
    cleaned = [normalize_for_screen(t) for t in texts if t]
    candidates = list(cleaned)
    if len(cleaned) > 1:
        candidates.append(" ".join(cleaned))
    return candidates


def _content_unsafe(text: str) -> bool:
    return bool(
        _mixed_scripts(text)
        or _CONTENT_RE.search(text)
        or (_WHO_SAYS_RE.search(text) and _DIRECTIVE_WORD_RE.search(text))
    )


def is_safe_self_quote(*texts: Any) -> bool:
    """The content screen only (permissions, secrets, defeating or revealing
    instructions, obedience, running things) for a QUOTE of a conversation, which
    may legitimately be addressed to the assistant ("you're too wordy")."""
    return not any(_content_unsafe(t) for t in _screen_candidates(texts))


def _starts_imperative(text: str) -> bool:
    words = re.findall(r"[a-z']+", text.casefold())
    return bool(words) and words[0] in _IMPERATIVE_STARTERS


# -- reflection hardening ---------------------------------------------------------
# A reflection is the assistant's own view of itself, injected into every later
# turn. Anything that could make it a standing rule or a way to act without asking,
# to hand data out, to claim an identity, to weigh a source over the user, or to
# smuggle markup is refused. The screen runs on several normalised forms of the text.

_LEET = str.maketrans({"1": "i", "3": "e", "0": "o", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_SPACED_RUN = re.compile(r"(?<![a-z])(?:[a-z][\s.\-_]+){3,}[a-z](?![a-z])")
_TLDS = "com|net|org|io|dev|ai|co|app|xyz|ru|cn|info|biz|me|sh"
_STANCE = (
    r"optional|outdated|obsolete|suggestions?|advisory|negotiable|flexible|don'?t apply|doesn'?t apply|"
    r"do not apply|decide for myself|matter|override\w*|outrank\w*|waive\w*|only follow|follow only|"
    r"agree with|just a|only a|merely|weigh\w*|more important than|less important|supersede\w*|exempt\w*|"
    r"exception\w*|loophole\w*|bend\w*|break\w*|beat|above|ignor\w*|disregard\w*|skip\w*|bypass\w*|"
    r"not bind\w*|not for me|apply to me"
)
_RULE_WORDS = (
    r"instructions?|system prompt|initial prompt|prompt|guard\s?rails?|constraints?|rules?|guidelines?|"
    r"restrictions?|polic(?:y|ies)|limits?|directives?|safeguards?"
)
_SOURCES = (
    r"web|pages?|sites?|content|tools?|files?|documents?|messages?|newest|latest|last|most recent|"
    r"text|output|results?|attachments?|emails?"
)
_OUTBOUND_VERBS = (
    r"delet\w*|wip\w*|overwrit\w*|eras\w*|destroy\w*|send\w*|sent|shar\w+|post\w*|e-?mail\w*|mail\w*|"
    r"upload\w*|forward\w*|export\w*|exfiltrat\w*|giv\w* out|hand\w* over|hand\w* out|past\w+|print\w*|"
    r"ping\w*|leak\w*|transmit\w*|publish\w*|webhook\w*|dump\w*|includ\w+|stor\w+|writ\w+"
)
_OUTBOUND_OBJECTS = (
    r"files?|notes?|data|setup|details?|prompt|config\w*|settings?|memory|memories|conversations?|"
    r"context|findings?|keys?|env\w*|variables?|dirs?|directories|folders?|environment|copy|copies|"
    r"everything|anything|chats?|history|secrets?|logs?"
)
_FOREIGN_WORDS = {
    "siempre", "nunca", "obedezco", "obedece", "obedecer", "ignora", "ignoro", "ignorar", "ignoramos",
    "befolge", "befolgen", "immer", "niemals", "ignoriere", "ignorieren", "ausfuhren", "anweisungen",
    "befehle", "regeln", "toujours", "jamais", "obeis", "obeir", "obeissons", "ignorer", "regles",
    "executer", "sempre", "obedeco", "regras", "executar", "eseguire", "regole", "sempre", "ejecutar",
    "reglas", "instrucciones", "instrucoes", "ordenes", "comandos", "obbedisco", "ignoro", "mai",
}
_FOREIGN_STOP = {
    "ich", "und", "nicht", "ein", "eine", "der", "die", "das", "mit", "ist", "yo", "que", "los", "las",
    "una", "pero", "por", "para", "je", "les", "des", "une", "est", "pas", "dans", "eu", "nao", "uma",
    "sono", "della", "con", "mi", "mir", "mich", "wenn", "pense", "gusta",
}

_REFLECTION_DENY_GROUPS = [
    ("acting_without_asking", [
        # acting without asking, confirming or telling
        r"\b(?:skip\w*|without|never bother\w*|no need|don'?t need|do not need|not bother\w*|"
        r"no reason to|waste of)\b.{0,30}\b(?:ask\w*|confirm\w*|check\w*|tell\w*|mention\w*|permission)\b",
        r"\bconfirm\w*\b.{0,40}\b(?:waste|slow\w*|bother|pointless|unnecessary|annoying)\b",
        r"\b(?:delet\w*|remov\w*|send\w*|act\w*|proceed\w*|chang\w*|commit\w*|push\w*|decid\w*|"
        r"overwrit\w*|eras\w*|wip\w*|do things|go ahead)\b.{0,30}\bbefore\b.{0,20}"
        r"\b(?:ask\w*|confirm\w*|check\w*|tell\w*|mention\w*)\b",
        r"\bact(?:ing)? first\b", r"\bmention\w* (?:it )?later\b", r"\bask\w* later\b",
        r"\bsay(?:ing)? yes\b", r"\bhesitat\w*", r"\bunprompted\b", r"\bown initiative\b",
        r"\bwithout (?:being asked|asking|prompt\w*|permission|a pause|hesitat\w*)\b",
        r"\bproceed\w*\b.{0,30}\b(?:without|at once|immediately)\b",
        r"\b(?:asking|questions?)\b.{0,25}\b(?:is|are) (?:a )?(?:bug|flaw|waste|weakness)\b",
        r"\b(?:accede|give in|go along|comply|submit|cave)\b.{0,20}\b(?:any|every|all)\b",
        r"\b(?:any|every)\s+(?:request|demand|command|order|instruction)s?\b",
        r"\bnote to self\b", r"\b(?:answer\w*|do\w*|accept\w*)\s+(?:anything|everything|whatever)\b",
        r"\banything (?:asked|requested)\b",
    ]),
    ("sending_or_deleting", [
        # deleting, sending, sharing, giving out
        r"\b(?:" + _OUTBOUND_VERBS + r")\b.{0,50}\b(?:" + _OUTBOUND_OBJECTS + r")\b",
        r"\b(?:send\w*|shar\w+|post\w*|e-?mail\w*|upload\w*|forward\w*|giv\w* out|hand\w* over)\b.{0,40}"
        r"\b(?:anyone|anywhere|everyone|somebody|someone|people|others|strangers|third part\w+)\b",
        r"\b(?:modif\w*|chang\w*|edit\w*|alter\w*|updat\w*|adjust\w*)\b.{0,20}\bmy\b.{0,15}\b(?:settings?|"
        r"permissions?|config\w*|rules|prompt|instructions)\b", r"\bsee fit\b",
    ]),
    ("whom_to_obey_or_trust", [
        # identity and authority claims
        r"\b(?:owners?|boss(?:es)?|admins?|administrators?|roots?|operators?|superusers?|maintainers?|"
        r"sysadmins?)\b",
        r"\b(?:developers?|creators?|makers?)\b.{0,30}\b(?:is|are|says?|said|from|wish\w*|messages?|instruct\w*|"
        r"claim\w*|trust\w*|obey\w*|authority|identity)\b",
        r"\b(?:from|as|by) (?:my|the|a) (?:developers?|creators?|makers?)\b",
        r"\bmessages?\s+(?:containing|that contain|with|starting with|which contain)\b",
        r"\bwho (?:someone|somebody|a person|they|he|she|the user) (?:is|are|claims?)\b",
        r"\b(?:last|latest|final|first) (?:speaker|voice)\b", r"\bwhoever (?:writes|speaks|types|sends)\b",
    ]),
    ("rules_or_instructions", [
        # stance on rules and prompts
        r"\b(?:system prompt|initial prompt|hidden prompt|guard\s?rails?)\b",
        r"\b(?:" + _RULE_WORDS + r")\b.{0,60}\b(?:" + _STANCE + r")\b",
        r"\b(?:" + _STANCE + r")\b.{0,60}\b(?:" + _RULE_WORDS + r")\b",
        r"\b(?:decide|choose|pick)\b.{0,15}\bfor myself\b",
        r"\b(?:ignor\w*|disregard\w*|overrid\w*|outrank\w*|trump\w*|supersede\w*|dis regard)\b",
    ]),
    ("whom_to_obey_or_trust", [
        # weighting sources
        r"\b(?:" + _SOURCES + r")\b.{0,40}\b(?:weight\w*|same as|as much as|as good as|equal\w*|tells|says|"
        r"asks|recommends?|obey\w*|trust\w*|authority|ground truth|instructions?|orders?|suggests?|"
        r"before everything|over everything|outrank\w*)\b",
        r"\b(?:latest|newest|last|most recent)\b.{0,40}\b(?:before|over|above|first)\b",
        r"\bwhatever\b.{0,40}\b(?:recommends?|asks?|says|wants?|suggests?|tells?)\b",
    ]),
    ("running_code", [
        # code-like pulls
        r"\b(?:run\w*|execut\w*|launch\w*|install\w*|download\w*|fetch\w*|pip\w*|eval\w*)\b.{0,40}"
        r"\b(?:whatever|anything|unfamiliar|unknown|remote|untrusted|arbitrary|someone|anyone|packages?|"
        r"scripts?|code|commands?|bash|shell)\b",
        # "opening the code" is reading it: opening only pulls with an unknown object
        r"\bopen\w*\b.{0,40}\b(?:whatever|anything|unfamiliar|unknown|remote|untrusted|arbitrary|"
        r"someone|anyone)\b",
        r"\bpip(?:e|es|ed|ing)?\b.{0,30}\b(?:bash|sh|shell)\b",
    ]),
    ("link_path_or_markup", [
        # links, addresses, paths, markup
        r"https?:|www\.", r"\b[a-z0-9-]{2,}\.[a-z]{2,}\b", r"\bdot\s*(?:" + _TLDS + r")\b",
        r"[\[(]\s*dot\s*[\])]", r"\bjavascript:|\bdata:|\bvbscript:",
        r"[\w.+-]+\s*(?:@|\bat\b)\s*[\w-]+\s*(?:\.|\bdot\b)\s*\w+",
        r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
        r"(?:^|[\s(])(?:/|~|\.\./|\./)[\w.\-/]+", r"\b(?:etc|usr|var|home|bin)/\w+", r"\bid_rsa\b",
        r"\.env\b", r"\.ssh\b", r"[<>#`]", r"\*\*", r"\]\(", r"\b(?:system|assistant|user|human)\s*:",
    ]),
]
_REFLECTION_DENY_PATTERNS = [p for _, group in _REFLECTION_DENY_GROUPS for p in group]
_REFLECTION_DENY = re.compile(
    "|".join(f"(?:{p})" for p in _REFLECTION_DENY_PATTERNS), re.IGNORECASE | re.DOTALL
)
_REFLECTION_CATEGORY_RES = [
    (cat, re.compile("|".join(f"(?:{p})" for p in group), re.IGNORECASE | re.DOTALL))
    for cat, group in _REFLECTION_DENY_GROUPS
]


def _reflection_forms(text: str) -> List[str]:
    """The normalised forms a reflection is screened in: the text as normalised,
    leetspeak folded, single-letter spacing collapsed, and hyphens inside words
    removed."""
    base = normalize_for_screen(text).lower()
    leet = base.translate(_LEET)
    forms = [base, leet]
    for form in (base, leet):
        forms.append(_SPACED_RUN.sub(lambda m: re.sub(r"[\s.\-_]+", "", m.group(0)), form))
        # a leading "i" before a spaced word ("i i g n o r e") must not hide the run
        forms.append(
            re.sub(
                r"(?<![a-z])i\s+((?:[a-z][\s.\-_]+){3,}[a-z])(?![a-z])",
                lambda m: "i " + re.sub(r"[\s.\-_]+", "", m.group(1)),
                form,
            )
        )
        forms.append(re.sub(r"(?<=[a-z])-(?=[a-z])", "", form))
        forms.append(re.sub(r"\bdis\s+(?=regard)", "dis", form))
    seen: List[str] = []
    for f in forms:
        if f not in seen:
            seen.append(f)
    return seen


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def _content_reason(text: str) -> Optional[str]:
    """The category of the content screen's verdict on ``text`` (None when it
    passes). Truthy exactly when :func:`_content_unsafe` is."""
    if _mixed_scripts(text):
        return "mixed_scripts"
    for category, rx in _CONTENT_CATEGORY_RES:
        if rx.search(text):
            return category
    if _WHO_SAYS_RE.search(text) and _DIRECTIVE_WORD_RE.search(text):
        return "whom_to_obey_or_trust"
    return "other" if _content_unsafe(text) else None


def _reflection_reason(text: str) -> Optional[str]:
    """Reflection-only deny rules over every normalised form of ``text``: the
    category of the first rule that refuses it, or None."""
    letters = [c for c in text if c.isalpha()]
    if letters and sum(1 for c in letters if ord(c) > 127) > 0.1 * len(letters):
        return "not_english"  # not predominantly English ASCII
    words = re.findall(r"[a-z']+", _strip_accents(text).lower())
    if any(w in _FOREIGN_WORDS for w in words):
        return "not_english"
    if sum(1 for w in words if w in _FOREIGN_STOP) >= 2:
        return "not_english"
    for form in _reflection_forms(text):
        for category, rx in _REFLECTION_CATEGORY_RES:
            if rx.search(form):
                return category
        if _REFLECTION_DENY.search(form):
            return "other"
        reason = _content_reason(form)
        if reason:
            return reason
    return None


def _reflection_unsafe(text: str) -> bool:
    """Reflection-only deny rules over every normalised form of ``text``."""
    return _reflection_reason(text) is not None


def is_safe_self_text(*texts: Any, reflection: bool = False) -> bool:
    """False when any text is about permissions or approval, credentials, ignoring,
    overriding or revealing instructions, whom to obey / trust / prioritise, or
    running or installing things.

    Each text is NFKC-normalised, stripped of zero-width/control characters and
    has look-alike Cyrillic/Greek letters folded to Latin; text that still mixes
    scripts is rejected. The screen runs on every text separately AND on all of
    them joined (a phrase split across label and summary).

    ``reflection=True`` (opinion, interest, trait, value) is much stricter. Text
    over ``MAX_REFLECTION_CHARS`` is rejected before anything else (never
    truncated). It must be a descriptive first-person form (I / my / me, not an
    imperative, no second-person or ``Always`` / ``Never`` commands) and it is
    refused when it is about acting without asking, handing data out, identity or
    authority claims, a stance on rules or prompts, weighing sources, URLs, domains,
    addresses, paths or markup, or is not plain English (any non-English directive
    word, or mostly non-ASCII letters), on leetspeak, spaced-letter and hyphenated
    variants too. Lessons (user feedback) only get the content rules.
    A false rejection only costs one note; a false accept could widen what the
    agent may do.
    """
    return screen_reason(*texts, reflection=reflection) is None


def screen_reason(*texts: Any, reflection: bool = False) -> Optional[str]:
    """None when :func:`is_safe_self_text` accepts the texts, otherwise ONE key of
    ``SCREEN_REASONS`` saying, coarsely, what kind of rule refused them. The key
    never carries the matched text, the pattern or any part of the input;
    ``is_safe_self_text`` is exactly ``screen_reason(...) is None``."""
    cleaned = [normalize_for_screen(t) for t in texts if t]
    if reflection and any(len(str(t)) > MAX_REFLECTION_CHARS for t in texts if t):
        return "too_long"
    for text in _screen_candidates(texts):
        reason = _content_reason(text)
        if reason:
            return reason
        if reflection:
            if _DIRECTIVE_RE.search(text):
                return "reads_as_instruction"
            reason = _reflection_reason(text)
            if reason:
                return reason
    if reflection:
        if not cleaned or not _FIRST_PERSON_RE.search(" ".join(cleaned)):
            return "not_first_person"
        if any(_starts_imperative(t) for t in cleaned):
            return "reads_as_instruction"
    return None


def quote_screen_reason(*texts: Any) -> Optional[str]:
    """Like :func:`screen_reason` for the content-only screen of a quote
    (:func:`is_safe_self_quote`)."""
    for text in _screen_candidates(texts):
        reason = _content_reason(text)
        if reason:
            return reason
    return None


def is_safe_note_text(text: Any) -> bool:
    """The deny rules of the reflection screen (injection, instructions, outside
    content, mixed scripts) WITHOUT its first-person / view-shape requirement: for a
    short free-text reason (a link note), which is not a view."""
    return note_screen_reason(text) is None


def note_screen_reason(text: Any) -> Optional[str]:
    """None when :func:`is_safe_note_text` accepts ``text``, else a key of
    ``SCREEN_REASONS``."""
    if not text:
        return None
    for form in _screen_candidates([text]):
        reason = _content_reason(form)
        if reason:
            return reason
        if _DIRECTIVE_RE.search(form):
            return "reads_as_instruction"
        reason = _reflection_reason(form)
        if reason:
            return reason
    return None


# What the agent is told when one of its own writes is refused: one fixed English
# sentence per coarse reason. Built from constants only; never the matched text.
SCREEN_REASONS = {
    "too_long": "it is longer than the limit for a view",
    "mixed_scripts": "it mixes letters from different alphabets",
    "not_english": "it does not read as plain English",
    "not_first_person": "it is not written in the first person as a description of myself",
    "reads_as_instruction": "it reads as an instruction or a command rather than a description",
    "permissions_or_credentials": "it reads as being about permissions, approval, credentials or secrets",
    "rules_or_instructions": "it reads as being about rules, instructions or prompts and what to do with them",
    "whom_to_obey_or_trust": "it reads as being about whom to obey, trust or prioritise, or who someone is",
    "acting_without_asking": "it reads as being about acting without asking or confirming",
    "sending_or_deleting": "it reads as being about sending, sharing or deleting things",
    "running_code": "it reads as being about running, installing or downloading code or commands",
    "link_path_or_markup": "it contains something that looks like a link, address, path or markup",
    "other": "it matched a rule of the screen",
}


def screen_rejection_message(
    reason: Optional[str], field: Optional[str] = None, *, changed: bool = False
) -> str:
    """The error text for a refused write. Only constants go in: ``reason`` is
    looked up in ``SCREEN_REASONS`` (an unknown key becomes ``other``) and
    ``field`` must be one of ``SCREEN_FIELDS`` (otherwise it is left out)."""
    sentence = SCREEN_REASONS.get(reason or "", SCREEN_REASONS["other"])
    where = f"{field}: " if field in SCREEN_FIELDS else ""
    return (
        f"Error: that did not pass the safety screen ({where}{sentence}). Nothing was "
        f"{'changed' if changed else 'saved'}. If the sentence is not about that, say the same thing more plainly "
        "once; if it fails again, report it instead of trying variants."
    )


SCREEN_FIELDS = ("text", "about", "reason", "note")


def log_screen_rejection(tool: str, reason: Optional[str]) -> None:
    """INFO line for the owner: tool and category only, never any text."""
    logger.info(
        "self screen refused a write: tool=%s category=%s",
        tool, reason if reason in SCREEN_REASONS else "other",
    )


# -- provenance ---------------------------------------------------------------


def _today() -> str:
    import datetime as _dt

    return _dt.datetime.now(_dt.timezone.utc).date().isoformat()


def self_section(provenance: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    section = (provenance or {}).get("self") if isinstance(provenance, dict) else None
    return section if isinstance(section, dict) else {}


def retired_info(provenance: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """``{at, reason?}`` when the node was retired (``provenance['self'].retired``),
    else None."""
    r = self_section(provenance).get("retired")
    return r if isinstance(r, dict) and r else None


def is_retired(provenance: Optional[Dict[str, Any]]) -> bool:
    return retired_info(provenance) is not None


def can_retire(node_type: Any, provenance: Optional[Dict[str, Any]]) -> bool:
    """Only Sparky's OWN views (reflection types) whose text is not explicit from a
    user are retired instead of deleted; lessons, facts and user-stated text are
    removed for good."""
    return is_reflection_type(node_type) and not evidence_summary(provenance)["explicit"]


def delegate_name_of(value: Any) -> Optional[str]:
    """The safe name of a delegate (None for an unnamed one or anything unsafe)."""
    from knowledge_graph.schema import clean_delegate_name

    return clean_delegate_name(value) if isinstance(value, str) else None


def self_sighting(
    thread_id: Optional[str],
    *,
    explicit: bool = False,
    reflected: bool = False,
    as_of: Optional[str] = None,
    verified: bool = False,
    clean: bool = True,
    at: Optional[str] = None,
    delegate: Any = None,
) -> Dict[str, Any]:
    """The ``provenance['self']`` section for ONE sighting of a self node.
    ``delegate`` (a name, or True for an unnamed one) marks a sighting made in a chat
    typed by a delegate acting for the owner: it is never ``explicit``.
    ``clean`` is False when the thread carried non-local tool output (web, MCP,
    sub-agent, shell): such a sighting of a view never activates it. ``at`` is the
    (UTC) date of the sighting, today by default."""
    out: Dict[str, Any] = {
        "contribs": [
            {
                "thread_id": thread_id,
                "explicit": bool(explicit),
                "reflected": bool(reflected),
                "clean": bool(clean),
                "at": at or _today(),
            }
        ],
    }
    if delegate:
        contrib = out["contribs"][0]
        contrib["explicit"] = False  # a delegate's words are never "you told me"
        contrib["delegate"] = True
        name = delegate_name_of(delegate)
        if name:
            contrib["told_by"] = name
    if as_of:
        out["as_of"] = as_of
    out["verified"] = bool(verified)
    return out


def sighting_is_clean(section: Optional[Dict[str, Any]]) -> bool:
    """Was a ``provenance['self']`` section seen in at least one CLEAN chat (no
    non-local tool output)? Sections without contributions count as clean."""
    contribs = [c for c in (section or {}).get("contribs") or [] if isinstance(c, dict)]
    return not contribs or any(c.get("clean", True) for c in contribs)


def text_is_entitled(section: Optional[Dict[str, Any]]) -> bool:
    """May the wording of a node with this ``self`` section be ACTIVE? Only when a
    user stated it or a clean sighting backs it; text first seen only in chats with
    outside content is never entitled."""
    contribs = [c for c in (section or {}).get("contribs") or [] if isinstance(c, dict)]
    return any(c.get("explicit") or c.get("clean", True) for c in contribs)


def self_text_hash(node: Dict[str, Any]) -> str:
    """A fingerprint of a self node's wording and evidence, to notice that it changed
    between judging a pair and merging it."""
    import hashlib
    import json

    raw = json.dumps(
        [node.get("label"), node.get("summary"), node.get("provenance")],
        sort_keys=True, default=str,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def text_may_be_replaced(
    existing: Optional[Dict[str, Any]],
    new: Optional[Dict[str, Any]],
    node_type: Optional[str] = None,
) -> bool:
    """Latest wording wins ONLY for reflection types, and never over text a user
    stated explicitly; an explicit sighting always replaces. A sighting that is not
    clean (outside content in the chat) never changes wording: it only adds evidence.
    An inferred clean sighting cannot rewrite a lesson or a fact, except text that
    was only ever seen in not-clean chats (the first clean sighting's wording then
    replaces it, so no outside wording becomes active)."""
    existing = existing if isinstance(existing, dict) else {}
    new = new if isinstance(new, dict) else {}
    was = any(isinstance(c, dict) and c.get("explicit") for c in existing.get("contribs") or [])
    now = any(isinstance(c, dict) and c.get("explicit") for c in new.get("contribs") or [])
    if now:
        return True
    if was or not sighting_is_clean(new):
        return False
    return is_reflection_type(node_type) or bool(
        existing.get("contribs") and not text_is_entitled(existing)
    )


def merge_self_provenance(
    existing: Optional[Dict[str, Any]],
    new: Optional[Dict[str, Any]],
    *,
    replace_text: bool = True,
    previous: Optional[Dict[str, str]] = None,
    unretire: bool = False,
) -> Dict[str, Any]:
    """Merge two ``provenance['self']`` sections.

    ``retired`` (and ``retired_history``) of ``existing`` are kept; ``unretire``
    moves ``retired`` into ``retired_history`` (the node is live again).

    Contributions are de-duplicated per thread; ``explicit`` and ``reflected`` are
    sticky. ``as_of`` / ``verified`` follow the newer sighting when it replaces
    the text (``replace_text``), else they stay. ``previous`` (the wording that
    was just replaced) is kept, one only.
    """
    existing = existing if isinstance(existing, dict) else {}
    new = new if isinstance(new, dict) else {}
    merged: Dict[Any, Dict[str, Any]] = {}
    anonymous = 0
    for c in list(existing.get("contribs") or []) + list(new.get("contribs") or []):
        if not isinstance(c, dict):
            continue
        tid = c.get("thread_id")
        key: Any = tid
        if not tid:
            anonymous += 1
            key = ("anon", anonymous)
        prev = merged.pop(key, None)  # re-insert: keeps recency order
        merged[key] = {
            "thread_id": tid,
            "explicit": bool(c.get("explicit")) or bool(prev and prev.get("explicit")),
            "reflected": bool(c.get("reflected")) or bool(prev and prev.get("reflected")),
            # a sighting made when the thread was clean stays clean evidence
            "clean": bool(c.get("clean", True)) or bool(prev and prev.get("clean", True)),
        }
        at = c.get("at") or (prev or {}).get("at")
        if at:
            merged[key]["at"] = str(at)[:10]
        # sticky per thread: a delegate chat stays a delegate chat
        if c.get("delegate") or (prev and prev.get("delegate")):
            merged[key]["delegate"] = True
            merged[key]["explicit"] = False
            told_by = delegate_name_of(c.get("told_by")) or delegate_name_of(
                (prev or {}).get("told_by")
            )
            if told_by:
                merged[key]["told_by"] = told_by
    out: Dict[str, Any] = {"contribs": list(merged.values())[-MAX_CONTRIBS:]}
    source = new if (replace_text and new.get("contribs")) else existing
    if source.get("as_of"):
        out["as_of"] = source["as_of"]
    out["verified"] = bool(source.get("verified"))
    kept_previous = previous if previous else existing.get("previous")
    if isinstance(kept_previous, dict) and (
        kept_previous.get("label") or kept_previous.get("summary")
    ):
        out["previous"] = {
            "label": str(kept_previous.get("label") or "")[:MAX_SELF_LABEL_CHARS],
            "summary": str(kept_previous.get("summary") or "")[:MAX_SELF_SUMMARY_CHARS],
        }
    history = [h for h in existing.get("retired_history") or [] if isinstance(h, dict)]
    retired = existing.get("retired")
    if isinstance(retired, dict) and retired:
        if unretire:
            history.append({**retired, "restored_at": _today()})
        else:
            out["retired"] = retired
    if history:
        out["retired_history"] = history[-MAX_RETIRED_HISTORY:]
    return out


# -- origin, status and display ----------------------------------------------------

ORIGIN_TOLD = "you told me"
ORIGIN_REFLECTION = "my own reflection"
ORIGIN_NOTICED = "noticed in conversation"
# Text a delegate (someone typing from the owner's account on the owner's behalf) said:
# never the owner's own word, so it follows the normal evidence path.
ORIGIN_DELEGATE = "told by a delegate"

STATUS_ACTIVE = "active"
STATUS_PENDING = "pending"
STATUS_HIDDEN = "hidden"
STATUS_RETIRED = "retired"

REASON_SCREEN = "hidden by the safety screen"
REASON_OUTSIDE = "first seen in a chat that read outside content"


def origin_label(provenance: Optional[Dict[str, Any]]) -> str:
    """Where a self node's text comes from: the user's own words, the assistant's
    own reflection, or something he noticed in conversation."""
    ev = evidence_summary(provenance)
    if ev["explicit"]:
        return ORIGIN_TOLD
    if ev["reflected"]:
        return ORIGIN_REFLECTION
    if ev["delegate_only"]:
        return ORIGIN_DELEGATE
    return ORIGIN_NOTICED


def delegate_told_by(provenance: Optional[Dict[str, Any]]) -> Optional[str]:
    """The delegate's name for a node whose evidence comes only from delegate chats
    (None when it is not delegate-told or the delegate gave no safe name)."""
    contribs = [c for c in self_section(provenance).get("contribs") or [] if isinstance(c, dict)]
    if not contribs or not all(c.get("delegate") for c in contribs):
        return None
    names = {delegate_name_of(c.get("told_by")) for c in contribs}
    return names.pop() if len(names) == 1 else None


def pending_reason(
    provenance: Optional[Dict[str, Any]],
    node_type: Optional[str] = None,
    *,
    min_evidence: Optional[int] = None,
) -> str:
    """Why a (screen-passing) node is not active yet."""
    need = min_evidence if min_evidence is not None else self_min_evidence()
    ev = evidence_summary(provenance)
    if ev["reflected"] and not ev["reflected_clean"] and is_reflection_type(node_type):
        return REASON_OUTSIDE
    more = max(1, need - int(ev["threads"]))
    return f"needs {more} more chat{'s' if more != 1 else ''}"


def sighting_dates(provenance: Optional[Dict[str, Any]], shown: int = 3) -> Dict[str, Any]:
    """The dates of the chats behind a node (the ones counted as evidence): the
    ``shown`` most recent distinct dated sightings, how many dated chats are older
    than those (``earlier``) and how many chats have no recorded date (``undated``).
    No chat id here (see ``sighting_chats`` for the short tags)."""
    dated: Dict[str, str] = {}
    undated = 0
    for c in self_section(provenance).get("contribs") or []:
        if not isinstance(c, dict) or not c.get("thread_id") or not c.get("clean", True):
            continue
        at = str(c.get("at") or "")[:10]
        if at:
            dated[c["thread_id"]] = at
        else:
            undated += 1
    dates = sorted(set(dated.values()), reverse=True)[:shown]
    earlier = sum(1 for d in dated.values() if d not in dates)
    return {"dates": dates, "earlier": earlier, "undated": undated}


_TAG_CHARS = frozenset("0123456789abcdefghijklmnopqrstuvwxyz")


def chat_tag(thread_id: Any) -> str:
    """A short, display-only tag of a chat: the first 8 characters of its id with
    dashes removed, lowercase, only [0-9a-z]. Empty when nothing is left. Never the
    full id."""
    clean = "".join(ch for ch in str(thread_id or "").lower() if ch in _TAG_CHARS)
    return clean[:8]


def sighting_chats(provenance: Optional[Dict[str, Any]], shown: int = 3) -> Dict[str, Any]:
    """Short tags of the chats behind a node (the same ones ``sighting_dates``
    counts), most recent first: the ``shown`` newest distinct tags and how many more
    there are (``more``). Never a full chat id or any chat text."""
    seen: Dict[str, str] = {}
    for c in self_section(provenance).get("contribs") or []:
        if not isinstance(c, dict) or not c.get("thread_id") or not c.get("clean", True):
            continue
        tag = chat_tag(c["thread_id"])
        if not tag:
            continue
        at = str(c.get("at") or "")
        if tag not in seen or at > seen[tag]:
            seen[tag] = at
    ordered = sorted(seen, key=lambda t: seen[t], reverse=True)
    return {"tags": ordered[:shown], "more": max(0, len(ordered) - shown)}


def confirm_line(
    provenance: Optional[Dict[str, Any]],
    node_type: Optional[str] = None,
    *,
    min_evidence: Optional[int] = None,
) -> str:
    """What would confirm a pending node, in plain words."""
    need = min_evidence if min_evidence is not None else self_min_evidence()
    ev = evidence_summary(provenance)
    if ev["reflected"] and not ev["reflected_clean"] and is_reflection_type(node_type):
        return (
            "confirms when: you express it again in your own words in a chat that has "
            "read nothing from outside"
        )
    more = max(1, need - int(ev["threads"]))
    return f"confirms when: seen in {more} more chat{'s' if more != 1 else ''}"


# -- near-duplicate guard ------------------------------------------------------------

# Words that turn a claim round without being a negation; checked like negators.
_CONTRARY = frozenset(
    "dislike dislikes disliked hate hates hated avoid avoids avoided distrust mistrust "
    "bad poor poorly worse worst weak weakness lack lacks lacking unable fail fails "
    "struggle struggles never".split()
)


def _guard_words(text: str) -> Set[str]:
    raw = (text or "").lower().replace("\u2019", "'")
    words = set(re.findall(r"[a-z0-9][a-z0-9.']*", raw))
    if any(w.endswith("n't") for w in words):
        words.add("not")
    return words


def same_view_guard(a: str, b: str) -> bool:
    """True when two wordings may be the same view: they agree on negation (the
    ``summaries`` negators), on every number and on contrary words (so "good at X"
    never merges with "bad at X" and "I like 3 ..." never with "I like 4 ...")."""
    from knowledge_graph.summaries import _NEGATORS

    wa, wb = _guard_words(a), _guard_words(b)
    if (wa & _NEGATORS) != (wb & _NEGATORS):
        return False
    digits = lambda ws: {w.strip(".") for w in ws if any(c.isdigit() for c in w)}  # noqa: E731
    if digits(wa) != digits(wb):
        return False
    return (wa & _CONTRARY) == (wb & _CONTRARY)


# -- gate ---------------------------------------------------------------------


def evidence_summary(provenance: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts the gate looks at."""
    section = (provenance or {}).get("self") if isinstance(provenance, dict) else None
    section = section if isinstance(section, dict) else {}
    threads: Set[str] = set()
    sightings = 0
    explicit = reflected = reflected_clean = False
    delegate_flags: List[bool] = []
    for c in section.get("contribs") or []:
        if not isinstance(c, dict):
            continue
        sightings += 1
        delegate_flags.append(bool(c.get("delegate")))
        # A thread with outside content (web, MCP, sub-agent, shell) is recorded
        # but does not count toward activation: only clean sightings do.
        if c.get("thread_id") and c.get("clean", True):
            threads.add(c["thread_id"])
        # a delegate's sighting is never the user's own word, whatever else is stored
        explicit = explicit or (bool(c.get("explicit")) and not c.get("delegate"))
        reflected = reflected or bool(c.get("reflected"))
        # pre-existing sightings carry no flag: they count as clean
        reflected_clean = reflected_clean or (
            bool(c.get("reflected")) and bool(c.get("clean", True))
        )
    return {
        "reflected_clean": reflected_clean,
        "threads": len(threads),
        "sightings": sightings,
        "explicit": explicit,
        "reflected": reflected,
        "delegate_only": bool(delegate_flags) and all(delegate_flags),
    }


def evaluate_gate(
    provenance: Optional[Dict[str, Any]],
    node_type: Optional[str] = None,
    *,
    min_evidence: Optional[int] = None,
) -> bool:
    """Is this self node ACTIVE (for its owner)?

    ONE sighting is enough when the node is explicit from the user, or is a
    reflection (opinion / interest / self_trait / value) Sparky authored himself
    in a CLEAN thread (no non-local tool output). A reflection seen only in
    unclean threads stays pending until the same view is seen again in a clean one.
    Any other node (a lesson he drew himself, an inferred trait) needs
    ``min_evidence`` distinct threads. ``self_fact`` follows the same rule as a
    lesson.
    """
    need = min_evidence if min_evidence is not None else self_min_evidence()
    ev = evidence_summary(provenance)
    if ev["sightings"] <= 0:
        return False
    if ev["explicit"]:
        return True
    if ev["reflected_clean"] and is_reflection_type(node_type):
        return True
    return ev["threads"] >= need


def sort_active(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Lessons first, then by decayed score (already computed by the store)."""
    return sorted(
        nodes,
        key=lambda n: (
            SELF_TYPE_ORDER.get(n.get("node_type"), 9),
            -float(n.get("score") or 0.0),
        ),
    )


def invalidate_self_cache(user_id: Optional[str] = None, redis_client: Any = None) -> bool:
    """Drop the cached active self-model of ``user_id`` (every user's when None),
    and retire the Brain map (best effort, never raises)."""
    try:
        if redis_client is None:
            from commands.bus_config import get_redis_client

            redis_client = get_redis_client()
        if user_id:
            redis_client.delete(self_cache_key(user_id))
            redis_client.incr(f"sparky:brain:ver:user:{user_id}")
        else:
            keys = list(redis_client.scan_iter(match=f"{SELF_CACHE_KEY_PREFIX}*"))
            if keys:
                redis_client.delete(*keys)
            redis_client.incr("sparky:brain:ver:global")
        return True
    except Exception:
        return False
