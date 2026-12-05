"""Near-duplicate handling for note summaries.

A note that is seen again under the same label (or merged into another one) used to get
the new wording appended after the old one whenever the new text was not a literal
substring, so a persona note could end up holding the same claim four times in four
phrasings. ``adds_information`` is the test the merge uses before appending, and
``clean_summary`` renders (and repairs) a summary that already holds repeats.

A line is a repeat only when everything it says is already in another line: its words
(digits, short words and negations included) are a subset of that line's and the two agree
on negation. "has 3 dogs" / "has 4 dogs", "is allergic" / "is not allergic" and
"lives in Berlin" / "no longer lives in Berlin" are different claims, never repeats.
"""

from __future__ import annotations

import re
from typing import FrozenSet, List

_STOP = frozenset(
    "the a an and or of to in on for with is are was were be been has have had it its "
    "this that these those as at by from their his her they them user users also who "
    "whose which whom then than into over under about".split()
)
_NEGATORS = frozenset({"not", "no", "never", "longer", "cannot", "without", "none", "neither", "nor"})
_WORD = re.compile(r"[a-z0-9][a-z0-9.'_-]*")


def _tokens(text: str) -> FrozenSet[str]:
    out = set()
    for raw in _WORD.findall((text or "").lower()):
        w = raw.strip(".'-_")
        if raw.endswith("n't") or w.endswith("n't"):
            out.add("not")
            w = w[:-3]
        if not w or w in _STOP:
            continue
        # Crude stem for words (working / worked / works); digits stay exact.
        out.add(w if any(c.isdigit() for c in w) else w[:6])
    return frozenset(out)


def _neg(tokens: FrozenSet[str]) -> FrozenSet[str]:
    return tokens & _NEGATORS


def _lines(text: str) -> List[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def _repeats(tokens: FrozenSet[str], other: FrozenSet[str]) -> bool:
    return tokens <= other and _neg(tokens) == _neg(other)


def adds_information(existing: str, new: str) -> bool:
    """False when ``new`` only rephrases (or restates) a line of ``existing``."""
    toks = _tokens(new or "")
    if not toks:
        return False
    return not any(_repeats(toks, _tokens(ln)) for ln in _lines(existing))


def clean_summary(text: str) -> str:
    """One summary from text that holds repeated lines: the fullest wording of each
    claim is kept (in its original position), repeats are dropped."""
    lines = _lines(text)
    if len(lines) < 2:
        return " ".join((text or "").split())
    kept: List[int] = []
    for i in sorted(range(len(lines)), key=lambda i: (-len(lines[i]), i)):
        toks = _tokens(lines[i])
        if any(_repeats(toks, _tokens(lines[j])) for j in kept):
            continue
        kept.append(i)
    if len(kept) == len(lines):
        return text  # nothing repeated: leave it as it is
    return " ".join(lines[i] for i in sorted(kept))
