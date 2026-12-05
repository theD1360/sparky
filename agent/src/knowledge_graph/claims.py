"""Pure helpers for duplicate detection and labels (no database, no LLM).

* ``same_claim_threshold`` / ``private_note_merge_threshold``: the two cosine
  bars of the duplicate rules (see ``KGStore.upsert_node`` and the compiler's
  same-claim judge).
* ``type_family``: persona preference / style / trait describe the same kind of
  thing (how the user likes things), so for the same-claim check they are one
  family.
* ``label_overlap``: token overlap of two labels (stopwords ignored).
* ``better_label`` / ``short_label``: pick or build a short noun-phrase label
  that is never cut mid-word and never ends on a dangling stopword.
"""

from __future__ import annotations

import os
import re
from typing import Any, Optional, Tuple

from knowledge_graph.schema import normalize_label, sanitize_text

DEFAULT_SAME_CLAIM_THRESHOLD = 0.72
DEFAULT_PRIVATE_NOTE_MERGE_THRESHOLD = 0.80
DEFAULT_LABEL_OVERLAP = 0.5
MAX_LABEL = 60


def _env_float(name: str, default: float) -> float:
    try:
        value = float((os.getenv(name) or "").strip())
    except ValueError:
        return default
    return value if 0.0 < value <= 1.0 else default


def same_claim_threshold() -> float:
    """Cosine from which two notes sharing an entity (or subject) are put to the
    "same claim?" judge (``SPARKY_KG_SAME_CLAIM_THRESHOLD``, default 0.72)."""
    return _env_float("SPARKY_KG_SAME_CLAIM_THRESHOLD", DEFAULT_SAME_CLAIM_THRESHOLD)


def private_note_merge_threshold() -> float:
    """Lowered merge bar for a private domain note whose label overlaps an
    existing one a lot (``SPARKY_KG_PRIVATE_NOTE_MERGE_THRESHOLD``, 0.80)."""
    return _env_float(
        "SPARKY_KG_PRIVATE_NOTE_MERGE_THRESHOLD", DEFAULT_PRIVATE_NOTE_MERGE_THRESHOLD
    )


def label_overlap_min() -> float:
    return _env_float("SPARKY_KG_LABEL_OVERLAP", DEFAULT_LABEL_OVERLAP)


_PERSONA_STYLE_FAMILY = ("preference", "style", "trait")


def type_family(namespace: str, node_type: str) -> Tuple[str, ...]:
    """Node types compatible with ``node_type`` for the same-claim check."""
    if namespace == "persona" and node_type in _PERSONA_STYLE_FAMILY:
        return _PERSONA_STYLE_FAMILY
    if namespace == "domain" and node_type in ("concept", "fact"):
        return ("concept", "fact")
    return (node_type,)


_STOP = frozenset(
    "the a an of to and or in on at for with by from as is are was were be it its "
    "this that these those any all very at top line".split()
)
_DANGLING = frozenset(
    "the a an of to and or in on at for with by from as is are was were be any all "
    "very that which who whose when if but not so than then".split()
)


def _tokens(label: Any) -> set:
    return {
        t
        for t in re.findall(r"[\w\-\.]+", normalize_label(label))
        if len(t) > 1 and t not in _STOP
    }


def label_overlap(a: Any, b: Any) -> float:
    """|A ∩ B| / min(|A|, |B|) over content tokens (0 when either is empty)."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def label_looks_clipped(label: Any) -> bool:
    words = (label or "").strip().rstrip(".,;:!?").split()
    return bool(words) and (words[-1].casefold() in _DANGLING)


def better_label(existing: Optional[str], new: Optional[str]) -> str:
    """The label to keep when two notes about one claim merge: a complete one
    (not clipped on a dangling word), then the shorter, more specific one that is
    still at least 8 characters; ties keep the existing label."""
    existing = (existing or "").strip()
    new = (new or "").strip()
    if not new:
        return existing
    if not existing:
        return new

    def rank(label: str) -> tuple:
        return (
            label_looks_clipped(label),
            len(label) < 8,
            len(label) > MAX_LABEL + 20,
            len(label),
        )

    return new if rank(new) < rank(existing) else existing


_LEAD_RE = re.compile(
    r"^(?:for the record[,:]?\s*|remember (?:that\s*)?|keep in mind (?:that\s*)?|"
    r"note (?:that\s*)?|please\s+|fyi[,:]?\s*)+",
    re.IGNORECASE,
)
_SUBJECT_RE = re.compile(
    r"^(?:the user(?:'s|’s)?|user(?:'s|’s)?|i|my|we|our)\s+"
    r"(?:(?:really|always|usually|generally|also|just)\s+)?"
    r"(?:(?:wants?|prefers?|likes?|loves?|needs?|asked|asks|uses?|is|are|has|have|"
    r"decided|chose|works?|wishes|would like)(?:\s+to)?\s+)?",
    re.IGNORECASE,
)


def short_label(text: Any, limit: int = MAX_LABEL) -> str:
    """A short label for a statement: its first clause without filler openers,
    cut at a word boundary (never mid-word), at most ``limit`` characters, never
    ending on a dangling word such as "of" or "any"."""
    clean = " ".join(sanitize_text(text).split())
    if not clean:
        return ""
    whole = clean.rstrip(".,;:!?").strip()
    if len(whole) <= limit and not re.search(r"[.!?;]\s", whole):
        return whole  # already short and in one piece: keep the user's words
    clause = re.split(r"(?<=[.!?;])\s|[\n]| - ", clean, maxsplit=1)[0].strip()
    clause = _LEAD_RE.sub("", clause).strip()
    stripped = _SUBJECT_RE.sub("", clause).strip()
    if len(stripped) >= 6:
        clause = stripped
    clause = clause.rstrip(".,;:!?").strip()
    if not clause:
        clause = clean.rstrip(".,;:!?")
    if len(clause) > limit:
        cut = clause[:limit]
        if clause[limit] != " " and " " in cut:  # we are mid-word: back up
            cut = cut.rsplit(" ", 1)[0]
        clause = cut.strip() or clause[:limit]
    words = clause.split()
    while len(words) > 1 and words[-1].casefold().strip(",;:") in _DANGLING:
        words.pop()
    label = " ".join(words).strip(" ,;:-")
    return (label[:1].upper() + label[1:]) if label else ""


def label_is_acceptable(label: Any, limit: int = MAX_LABEL) -> bool:
    """A model-generated label we accept as is: non-empty, short, one line and
    not clipped on a dangling word."""
    label = (label or "").strip()
    return bool(label) and len(label) <= limit and "\n" not in label and not label_looks_clipped(label)
