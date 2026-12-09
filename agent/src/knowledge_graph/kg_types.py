"""Single code-level registry of knowledge-graph node types and relations.

Leaf module: it imports nothing from this package (not ``schema`` and not
``self_model``), so any module can import it without a cycle. The constants in
``schema.py`` / ``self_model.py`` / ``store.py`` and the extraction prompt text
are all derived from the tables below.

Flags:

* ``emittable``: the LLM extractor may produce it. ``False`` means the compiler
  or gap discovery generates it (``episode``, ``user``, ``proposal``,
  ``BRIDGES_GAP``) and the cleaner drops it from extractor output.
* ``mergeable``: a newly extracted node may be merged into an existing node of
  this type (never generated proposals, episodes, anchors or self nodes).
* ``default_relation``: relation of the anchor edge the compiler adds for a
  persona node of this type when the extractor gave none.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

DOMAIN = "domain"
PERSONA = "persona"
SELF = "self"


@dataclass(frozen=True)
class NodeTypeSpec:
    name: str
    namespace: str
    emittable: bool = True
    mergeable: bool = False
    default_relation: Optional[str] = None
    description: str = ""


@dataclass(frozen=True)
class RelationSpec:
    name: str
    namespace: str
    emittable: bool = True
    description: str = ""


NODE_TYPES: Tuple[NodeTypeSpec, ...] = (
    # -- domain (shared objective knowledge)
    NodeTypeSpec(
        "concept", DOMAIN, mergeable=True,
        description="an idea, technology or topic",
    ),
    NodeTypeSpec(
        "fact", DOMAIN, mergeable=True,
        description="a specific verifiable claim",
    ),
    NodeTypeSpec(
        "proposal", DOMAIN, emittable=False,
        description="a generated hypothesis bridging two concepts (gap discovery only)",
    ),
    NodeTypeSpec(
        "entity", DOMAIN, emittable=False,
        description=(
            "a person, project, organisation, product, system, place or file the "
            "notes are about (written by the compiler; private to one user unless "
            "it comes from cited knowledge)"
        ),
    ),
    NodeTypeSpec(
        "finding", DOMAIN, emittable=False,
        description=(
            "a diagnosis or root cause the agent established with tools, kept "
            "privately for one user and unverified (written by note_finding only; "
            "never merged, never shown in the per-turn context)"
        ),
    ),
    NodeTypeSpec(
        "document", DOMAIN, emittable=False,
        description=(
            "an uploaded file (written by document ingestion only; readable by the "
            "uploader, or by the current members of a team whose collection holds it; "
            "never merged, never shown in the per-turn context; on the Brain map only "
            "with include_documents, linked by meaning and never with its text)"
        ),
    ),
    NodeTypeSpec(
        "doc_chunk", DOMAIN, emittable=False,
        description=(
            "one passage of an uploaded document (written by document ingestion "
            "only; readable like its document, never merged, read only by "
            "search_documents)"
        ),
    ),
    NodeTypeSpec(
        "chat_chunk", DOMAIN, emittable=False,
        description=(
            "one passage (a user message with Sparky's reply) of one of the user's own "
            "chats (written by chat indexing only; private to that user, never merged, "
            "never in the per-turn context or on the Brain map, read only by "
            "search_chats and read_chat)"
        ),
    ),
    # -- persona (per user)
    NodeTypeSpec(
        "preference", PERSONA, mergeable=True, default_relation="PREFERS",
        description="something the user prefers",
    ),
    NodeTypeSpec(
        "trait", PERSONA, mergeable=True, default_relation="HAS_TRAIT",
        description="a stable characteristic of the user",
    ),
    NodeTypeSpec(
        "goal", PERSONA, mergeable=True, default_relation="WORKS_ON",
        description="something the user is working towards",
    ),
    NodeTypeSpec(
        "style", PERSONA, mergeable=True, default_relation="ADOPTS_STYLE",
        description="how the user likes to communicate or be answered",
    ),
    NodeTypeSpec(
        "fact", PERSONA, mergeable=True, default_relation="HAS_FACT",
        description=(
            "a personal fact the user stated: their name, pets, family, "
            "location, job, tools, units..."
        ),
    ),
    NodeTypeSpec(
        "episode", PERSONA, emittable=False,
        description="rolling summary of one chat (written by the compiler only)",
    ),
    NodeTypeSpec(
        "user", PERSONA, emittable=False,
        description="the per-user anchor node persona edges start from",
    ),
    # -- self (per-user model of the assistant)
    NodeTypeSpec(
        "lesson", SELF,
        description=(
            "a behavioural lesson, phrased as a general rule such as "
            '"Match reply length to the message; a one-word message gets a '
            'short reply"'
        ),
    ),
    NodeTypeSpec(
        "self_trait", SELF,
        description='a stable characteristic of the assistant, e.g. "I tend to run long when I explain architecture"',
    ),
    NodeTypeSpec(
        "self_fact", SELF,
        description="a fact about its own system, architecture or capabilities",
    ),
    NodeTypeSpec(
        "value", SELF,
        description='something the assistant cares about, e.g. "I value honesty over sounding confident"',
    ),
    NodeTypeSpec(
        "opinion", SELF,
        description='a view the assistant holds, e.g. "I believe short answers respect the reader\'s time"',
    ),
    NodeTypeSpec(
        "interest", SELF,
        description='something the assistant finds interesting or enjoys, e.g. "I find the Brain map fascinating"',
    ),
)

RELATIONS: Tuple[RelationSpec, ...] = (
    RelationSpec("RELATES_TO", DOMAIN),
    RelationSpec("SUPPORTS", DOMAIN),
    RelationSpec("CONTRADICTS", DOMAIN),
    RelationSpec("PART_OF", DOMAIN),
    RelationSpec("DEPENDS_ON", DOMAIN),
    RelationSpec(
        "BRIDGES_GAP", DOMAIN, emittable=False,
        description="links a generated proposal to the two concepts it bridges",
    ),
    RelationSpec(
        "ABOUT", DOMAIN, emittable=False,
        description="links a note to the entity it is about (stored on the domain namespace even when the note is a persona note)",
    ),
    RelationSpec(
        "ABOUT", SELF, emittable=False,
        description="links one of the user's self views (opinion, interest, trait, value) to an entity of that user it concerns",
    ),
    RelationSpec("PREFERS", PERSONA),
    RelationSpec("ADOPTS_STYLE", PERSONA),
    RelationSpec("WORKS_ON", PERSONA),
    RelationSpec("HAS_TRAIT", PERSONA),
    RelationSpec("HAS_FACT", PERSONA),
)


def node_type_specs(
    namespace: str, *, emittable: Optional[bool] = None
) -> Tuple[NodeTypeSpec, ...]:
    return tuple(
        s
        for s in NODE_TYPES
        if s.namespace == namespace and (emittable is None or s.emittable == emittable)
    )


def node_type_names(
    namespace: str, *, emittable: Optional[bool] = None
) -> Tuple[str, ...]:
    return tuple(s.name for s in node_type_specs(namespace, emittable=emittable))


def relation_specs(
    namespace: str, *, emittable: Optional[bool] = None
) -> Tuple[RelationSpec, ...]:
    return tuple(
        s
        for s in RELATIONS
        if s.namespace == namespace and (emittable is None or s.emittable == emittable)
    )


def relation_names(
    namespace: str, *, emittable: Optional[bool] = None
) -> Tuple[str, ...]:
    return tuple(s.name for s in relation_specs(namespace, emittable=emittable))


def node_type_spec(namespace: str, name: str) -> Optional[NodeTypeSpec]:
    for s in NODE_TYPES:
        if s.namespace == namespace and s.name == name:
            return s
    return None


def relation_spec(namespace: str, name: str) -> Optional[RelationSpec]:
    for s in RELATIONS:
        if s.namespace == namespace and s.name == name:
            return s
    return None


def mergeable_node_types() -> Tuple[str, ...]:
    """Types a new node may merge into, in registry order (a name shared by two
    namespaces appears once per namespace)."""
    return tuple(s.name for s in NODE_TYPES if s.mergeable)


def persona_default_relations() -> dict:
    return {
        s.name: s.default_relation
        for s in NODE_TYPES
        if s.namespace == PERSONA and s.default_relation
    }


def _join(items, conjunction: str) -> str:
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} {conjunction} {items[-1]}"


def format_node_types(
    namespace: str, *, conjunction: str = "or", descriptions: bool = False
) -> str:
    """Emittable types as prose: ``'a', 'b' or 'c'`` (optionally with the
    registry description in parentheses)."""
    parts = []
    for s in node_type_specs(namespace, emittable=True):
        text = f"'{s.name}'"
        if descriptions and s.description:
            text += f" ({s.description})"
        parts.append(text)
    return _join(parts, conjunction)


def format_relations(namespace: str, *, conjunction: str = "or") -> str:
    """Emittable relations as prose: ``A, B or C``."""
    return _join(relation_names(namespace, emittable=True), conjunction)


DOCS_BEGIN = "<!-- kg-registry:begin (generated from knowledge_graph/kg_types.py) -->"
DOCS_END = "<!-- kg-registry:end -->"


def _yn(flag: bool) -> str:
    return "yes" if flag else "no"


def render_docs_tables() -> str:
    """Markdown node-type and relation tables, as embedded in
    ``docs/knowledge_graph/knowledge_graph.md`` between ``DOCS_BEGIN`` and
    ``DOCS_END``."""
    lines = [
        "| Namespace | Node type | Extractor may emit | Merge target | Anchor relation | Meaning |",
        "|-----------|-----------|--------------------|--------------|-----------------|---------|",
    ]
    for s in NODE_TYPES:
        lines.append(
            f"| `{s.namespace}` | `{s.name}` | {_yn(s.emittable)} | {_yn(s.mergeable)} "
            f"| {'`' + s.default_relation + '`' if s.default_relation else '-'} "
            f"| {s.description or '-'} |"
        )
    lines += [
        "",
        "| Namespace | Relation | Extractor may emit | Meaning |",
        "|-----------|----------|--------------------|---------|",
    ]
    for r in RELATIONS:
        lines.append(
            f"| `{r.namespace}` | `{r.name}` | {_yn(r.emittable)} | {r.description or '-'} |"
        )
    return "\n".join(lines)
