"""Pydantic schema for graph deltas extracted from conversations.

``GraphDelta`` is handed to an LLM as a structured-output schema, so field
descriptions are written for the model. ``GraphDelta.normalized()`` then cleans
whatever the model produced without ever raising on sloppy output.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Tuple
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field, field_validator

DOMAIN_NODE_TYPES = ("concept", "fact", "proposal")
PERSONA_NODE_TYPES = ("preference", "trait", "goal", "style")

DOMAIN_RELATIONS = (
    "RELATES_TO",
    "SUPPORTS",
    "CONTRADICTS",
    "PART_OF",
    "DEPENDS_ON",
    "BRIDGES_GAP",
)
PERSONA_RELATIONS = ("PREFERS", "ADOPTS_STYLE", "WORKS_ON", "HAS_TRAIT")

# Reserved key a persona edge uses as its source: the per-user anchor node.
USER_ANCHOR_KEY = "user"

# Node types an LLM may emit (proposals are generated only by gap discovery).
_EMITTABLE_DOMAIN_TYPES = tuple(t for t in DOMAIN_NODE_TYPES if t != "proposal")


# Hard caps applied by ``GraphDelta.normalized()``.
MAX_LABEL_CHARS = 200
MAX_SUMMARY_CHARS = 2000
MAX_SNIPPET_CHARS = 500
MAX_URL_CHARS = 2000
MAX_URLS_PER_NODE = 10
MAX_NODES_PER_NAMESPACE = 40
MAX_EDGES_PER_NAMESPACE = 80


_TAG_RE = re.compile(r"<[^<>]*>")
_LEADING_MARKER_RE = re.compile(r"^(?:\s*(?:#{1,6}|[-*+>]|\d{1,3}[.)]))+\s*")


def sanitize_text(value: Any) -> str:
    """Make LLM-produced text safe to embed in another user's prompt.

    Strips markdown heading/list/quote markers at the start of each line,
    removes ``<...>`` tag-like sequences, drops control/format characters and
    collapses all whitespace (newlines included) into single spaces, so stored
    text can never open a new prompt section or smuggle in markup.
    """
    text = _coerce_str(value)
    if not text:
        return ""
    previous = None
    while previous != text:  # nested forms such as "<<b>b>" collapse fully
        previous = text
        text = _TAG_RE.sub(" ", text)
    lines = [
        _LEADING_MARKER_RE.sub("", ln) for ln in re.split(r"[\r\n\u2028\u2029]", text)
    ]
    text = " ".join(lines)
    text = "".join(
        " " if ch.isspace() else ch
        for ch in text
        if ch.isspace() or unicodedata.category(ch) not in ("Cc", "Cf")
    )
    return re.sub(r" {2,}", " ", text).strip()


def sanitize_url(value: Any) -> str:
    """Keep only plain http(s) URLs; drop credentials, query and fragment.

    Query strings and fragments can carry signed tokens or private parameters.
    Returns "" for anything else.
    """
    if not isinstance(value, str):
        return ""
    url = value.strip()
    if not url or any(
        ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf") for ch in url
    ):
        return ""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not host:
        return ""
    netloc = f"[{host}]" if ":" in host else host
    if port:
        netloc = f"{netloc}:{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, "", ""))


def _coerce_str(value: Any) -> str:
    """Leniently turn whatever an LLM produced into a string (never raises)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        return "\n".join(p for p in (_coerce_str(v) for v in value) if p)
    if isinstance(value, dict):
        return "\n".join(p for p in (_coerce_str(v) for v in value.values()) if p)
    return str(value)


def _coerce_urls(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        return [v for v in value if isinstance(v, str)]
    return []


def _coerce_items(value: Any) -> List[Any]:
    """Top-level list tolerance: None/non-list -> [], drop non-object entries."""
    if value is None:
        return []
    if isinstance(value, (dict, BaseModel)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [v for v in value if isinstance(v, (dict, BaseModel))]


class NodeCandidate(BaseModel):
    """A node proposed by the extractor."""

    key: str = Field(
        default="",
        description=(
            "Short unique id for this node within this response (e.g. 'n1' or "
            "'vector-db'). Edges refer to nodes by this key."
        ),
    )
    node_type: str = Field(
        default="",
        description=(
            "Domain nodes: 'concept' (an idea, technology or topic) or 'fact' "
            "(a specific verifiable claim). Persona nodes: 'preference', 'trait', "
            "'goal' or 'style'."
        ),
    )
    label: str = Field(
        default="", description="Short, canonical name of the node (a few words)."
    )
    summary: str = Field(
        default="",
        description="One or two sentences describing the node, self-contained.",
    )
    source_urls: List[str] = Field(
        default_factory=list,
        description=(
            "URLs of the sources that support this node. Required for domain "
            "nodes unless a verbatim snippet is given."
        ),
    )
    snippet: str = Field(
        default="",
        description="A short verbatim excerpt from the text that evidences this node.",
    )

    @field_validator("key", "node_type", "label", "summary", "snippet", mode="before")
    @classmethod
    def _lenient_text(cls, value: Any) -> Any:
        return _coerce_str(value)

    @field_validator("source_urls", mode="before")
    @classmethod
    def _urls_list(cls, value: Any) -> Any:
        return _coerce_urls(value)


class EdgeCandidate(BaseModel):
    """A relation proposed by the extractor."""

    source_key: str = Field(
        default="",
        description=(
            "Key of the source node. For persona edges this is always the "
            "reserved key 'user'."
        ),
    )
    target_key: str = Field(default="", description="Key of the target node.")
    relation: str = Field(
        default="",
        description=(
            "Domain: RELATES_TO, SUPPORTS, CONTRADICTS, PART_OF, DEPENDS_ON. "
            "Persona: PREFERS, ADOPTS_STYLE, WORKS_ON, HAS_TRAIT."
        ),
    )
    snippet: str = Field(
        default="", description="Short verbatim excerpt that evidences the relation."
    )

    @field_validator("source_key", "target_key", "relation", "snippet", mode="before")
    @classmethod
    def _lenient_text(cls, value: Any) -> Any:
        return _coerce_str(value)


class GraphDelta(BaseModel):
    """Knowledge extracted from one conversation or research report."""

    domain_nodes: List[NodeCandidate] = Field(
        default_factory=list,
        description=(
            "Objective knowledge (node_type 'concept' or 'fact'). Include an item "
            "ONLY when it is backed by a cited finding: give source_urls and/or a "
            "verbatim snippet. Never include speculation or the user's opinions."
        ),
    )
    domain_edges: List[EdgeCandidate] = Field(
        default_factory=list,
        description="Relations between domain_nodes, referenced by node key.",
    )
    persona_nodes: List[NodeCandidate] = Field(
        default_factory=list,
        description=(
            "Facts about the USER (node_type 'preference', 'trait', 'goal' or "
            "'style'): recurring preferences, technical depth, communication "
            "style, project goals and explicit feedback about how Claude should "
            "respond. Include only recurring or explicit signals, never one-off "
            "remarks."
        ),
    )
    persona_edges: List[EdgeCandidate] = Field(
        default_factory=list,
        description=(
            "Relations FROM the reserved key 'user' TO a persona node key, using "
            "PREFERS, ADOPTS_STYLE, WORKS_ON or HAS_TRAIT."
        ),
    )

    @field_validator(
        "domain_nodes", "domain_edges", "persona_nodes", "persona_edges", mode="before"
    )
    @classmethod
    def _lenient_list(cls, value: Any) -> Any:
        return _coerce_items(value)

    def is_empty(self) -> bool:
        return not (
            self.domain_nodes
            or self.domain_edges
            or self.persona_nodes
            or self.persona_edges
        )

    def normalized(self) -> "GraphDelta":
        """Return a cleaned copy. Never raises on sloppy model output."""
        domain_nodes, domain_keymap = _clean_nodes(
            self.domain_nodes, _EMITTABLE_DOMAIN_TYPES, require_citation=True
        )
        persona_nodes, persona_keymap = _clean_nodes(
            self.persona_nodes, PERSONA_NODE_TYPES, require_citation=False
        )
        domain_edges = _clean_edges(
            self.domain_edges, DOMAIN_RELATIONS, domain_keymap, allow_user_source=False
        )
        persona_edges = _clean_edges(
            self.persona_edges,
            PERSONA_RELATIONS,
            persona_keymap,
            allow_user_source=True,
        )
        return GraphDelta(
            domain_nodes=domain_nodes,
            domain_edges=domain_edges,
            persona_nodes=persona_nodes,
            persona_edges=persona_edges,
        )


def _clean_nodes(
    nodes: List[NodeCandidate],
    allowed_types: Tuple[str, ...],
    *,
    require_citation: bool,
) -> Tuple[List[NodeCandidate], Dict[str, str]]:
    """Filter and de-duplicate nodes; return them with a key -> kept-key map."""
    kept: List[NodeCandidate] = []
    keymap: Dict[str, str] = {}
    seen_labels: Dict[Tuple[str, str], str] = {}
    for node in nodes or []:
        if len(kept) >= MAX_NODES_PER_NAMESPACE:
            break
        try:
            key = (node.key or "").strip()
            node_type = (node.node_type or "").strip().lower()
            label = sanitize_text(node.label)[:MAX_LABEL_CHARS].strip()
            if not key or key == USER_ANCHOR_KEY or key in keymap:
                continue
            if node_type not in allowed_types or not label:
                continue
            urls: List[str] = []
            for url in node.source_urls or []:
                url = sanitize_url(url)
                url = url[:MAX_URL_CHARS]
                if url and url not in urls:
                    urls.append(url)
                if len(urls) >= MAX_URLS_PER_NODE:
                    break
            snippet = sanitize_text(node.snippet)[:MAX_SNIPPET_CHARS].strip()
            if require_citation and not urls and not snippet:
                continue
            dedup_key = (node_type, label.lower())
            if dedup_key in seen_labels:
                keymap[key] = seen_labels[dedup_key]
                continue
            seen_labels[dedup_key] = key
            keymap[key] = key
            kept.append(
                NodeCandidate(
                    key=key,
                    node_type=node_type,
                    label=label,
                    summary=sanitize_text(node.summary)[:MAX_SUMMARY_CHARS].strip(),
                    source_urls=urls,
                    snippet=snippet,
                )
            )
        except Exception:  # pragma: no cover - defensive against odd model output
            continue
    return kept, keymap


def _clean_edges(
    edges: List[EdgeCandidate],
    allowed_relations: Tuple[str, ...],
    keymap: Dict[str, str],
    *,
    allow_user_source: bool,
) -> List[EdgeCandidate]:
    out: List[EdgeCandidate] = []
    seen = set()
    for edge in edges or []:
        if len(out) >= MAX_EDGES_PER_NAMESPACE:
            break
        try:
            relation = (edge.relation or "").strip().upper()
            if relation not in allowed_relations:
                continue
            raw_source = (edge.source_key or "").strip()
            raw_target = (edge.target_key or "").strip()
            if allow_user_source and raw_source == USER_ANCHOR_KEY:
                source = USER_ANCHOR_KEY
            else:
                source = keymap.get(raw_source)
            target = keymap.get(raw_target)
            if source is None or target is None or source == target:
                continue
            ident = (source, target, relation)
            if ident in seen:
                continue
            seen.add(ident)
            out.append(
                EdgeCandidate(
                    source_key=source,
                    target_key=target,
                    relation=relation,
                    snippet=sanitize_text(edge.snippet)[:MAX_SNIPPET_CHARS].strip(),
                )
            )
        except Exception:  # pragma: no cover
            continue
    return out
