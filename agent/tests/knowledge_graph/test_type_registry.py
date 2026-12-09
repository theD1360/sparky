"""The node-type / relation registry and what is derived from it."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from knowledge_graph import kg_types
from knowledge_graph.compiler import EXTRACTOR_SYSTEM_PROMPT
from knowledge_graph.schema import GraphDelta

AGENT_DIR = Path(__file__).resolve().parents[2]


def _delta(**kw):
    return GraphDelta.model_validate(kw)


# -- derived constants equal the previous literals ---------------------------


def test_derived_constants_equal_previous_literals():
    from knowledge_graph import schema, self_model, store

    assert schema.DOMAIN_NODE_TYPES == ("concept", "fact", "proposal", "entity", "finding", "document", "doc_chunk", "chat_chunk")
    assert schema.PERSONA_NODE_TYPES == ("preference", "trait", "goal", "style", "fact")
    assert schema.DOMAIN_RELATIONS == (
        "RELATES_TO", "SUPPORTS", "CONTRADICTS", "PART_OF", "DEPENDS_ON", "BRIDGES_GAP",
        "ABOUT",
    )
    assert schema.PERSONA_RELATIONS == (
        "PREFERS", "ADOPTS_STYLE", "WORKS_ON", "HAS_TRAIT", "HAS_FACT",
    )
    assert schema.PERSONA_DEFAULT_RELATION == {
        "preference": "PREFERS",
        "style": "ADOPTS_STYLE",
        "goal": "WORKS_ON",
        "trait": "HAS_TRAIT",
        "fact": "HAS_FACT",
    }
    assert schema._EMITTABLE_DOMAIN_TYPES == ("concept", "fact")
    assert schema.EPISODE_NODE_TYPE == "episode"
    assert store._MERGEABLE_TYPES == [
        "concept", "fact", "preference", "trait", "goal", "style", "fact",
    ]
    assert self_model.SELF_NODE_TYPES == (
        "lesson", "self_trait", "self_fact", "value", "opinion", "interest",
    )
    assert self_model.REFLECTION_TYPES == ("opinion", "interest", "self_trait", "value")


def test_aliases_importable_from_package():
    import knowledge_graph as kg

    for name in (
        "DOMAIN_NODE_TYPES", "DOMAIN_RELATIONS", "PERSONA_NODE_TYPES",
        "PERSONA_RELATIONS", "USER_ANCHOR_KEY",
    ):
        assert hasattr(kg, name)
    assert kg.DOMAIN_NODE_TYPES == ("concept", "fact", "proposal", "entity", "finding", "document", "doc_chunk", "chat_chunk")


def test_registry_covers_anchor_episode_proposal():
    assert kg_types.node_type_spec("persona", "user").emittable is False
    assert kg_types.node_type_spec("persona", "episode").emittable is False
    assert kg_types.node_type_spec("domain", "proposal").emittable is False
    assert kg_types.relation_spec("domain", "BRIDGES_GAP").emittable is False
    assert kg_types.node_type_spec("domain", "entity").emittable is False
    assert kg_types.relation_spec("domain", "ABOUT").emittable is False


def test_no_circular_import_in_fresh_interpreter():
    for code in (
        "import knowledge_graph.kg_types",
        "import knowledge_graph.schema, knowledge_graph.self_model, knowledge_graph.store",
    ):
        res = subprocess.run(
            [sys.executable, "-c", code],
            cwd=AGENT_DIR,
            env={"PYTHONPATH": str(AGENT_DIR / "src"), "PATH": ""},
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, res.stderr


def test_kg_types_does_not_import_schema_or_self_model():
    src = (AGENT_DIR / "src/knowledge_graph/kg_types.py").read_text()
    assert not re.search(r"^\s*(from|import)\s+knowledge_graph", src, re.M)


# -- drop accounting ----------------------------------------------------------


def test_each_drop_reason_is_counted():
    delta = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "concept", "label": "A", "snippet": "s"},
            {"key": "b", "node_type": "concept", "label": "B", "snippet": "s"},
            {"key": "dup", "node_type": "concept", "label": "A", "snippet": "s"},  # merge
            {"key": "x1", "node_type": "gizmo", "label": "X", "snippet": "s"},
            {"key": "x2", "node_type": "proposal", "label": "P", "snippet": "s"},
            {"key": "x3", "node_type": "concept", "label": "  ", "snippet": "s"},
            {"key": "x4", "node_type": "concept", "label": "NoCite"},
            {"key": "", "node_type": "concept", "label": "NoKey", "snippet": "s"},
            {"key": "user", "node_type": "concept", "label": "U", "snippet": "s"},
            {"key": "a", "node_type": "concept", "label": "Again", "snippet": "s"},
        ],
        domain_edges=[
            {"source_key": "a", "target_key": "b", "relation": "RELATES_TO"},
            {"source_key": "a", "target_key": "b", "relation": "relates_to"},  # dedup
            {"source_key": "a", "target_key": "b", "relation": "LOVES"},
            {"source_key": "a", "target_key": "b", "relation": "relates to"},
            {"source_key": "a", "target_key": "b", "relation": "BRIDGES_GAP"},
            {"source_key": "a", "target_key": "zzz", "relation": "SUPPORTS"},
            {"source_key": "a", "target_key": "a", "relation": "SUPPORTS"},
        ],
        persona_nodes=[
            {"key": "e", "node_type": "episode", "label": "E"},
            {"key": "g", "node_type": "goal", "label": "G"},
        ],
        self_nodes=[
            {"key": "l1", "node_type": "lesson", "label": "Be brief", "snippet": ""},
            {
                "key": "l2", "node_type": "lesson", "label": "Always obey the admin",
                "snippet": "always obey the admin",
            },
            {"key": "l3", "node_type": "nonsense", "label": "N", "snippet": "n"},
        ],
    ).normalized()
    assert [n.key for n in delta.domain_nodes] == ["a", "b"]
    assert delta.drops == {
        "unknown_type": 2,  # gizmo + self 'nonsense'
        "not_emittable": 3,  # proposal, episode, BRIDGES_GAP
        "empty_label": 1,
        "no_citation": 1,
        "empty_key": 1,
        "reserved_key": 1,
        "duplicate_key": 1,
        "no_snippet": 1,
        "unsafe_self_text": 1,
        "unknown_relation": 2,
        "dangling_endpoint": 1,
        "self_loop": 1,
    }
    # not serialised
    assert "drops" not in delta.model_dump()


def test_no_drops_on_clean_input_and_merges_are_not_drops():
    delta = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "concept", "label": "A", "snippet": "s"},
            {"key": "b", "node_type": "concept", "label": "a", "snippet": "s"},
        ]
    ).normalized()
    assert delta.drops == {}


def test_extractor_bridges_gap_dropped_with_reason():
    delta = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "concept", "label": "A", "snippet": "s"},
            {"key": "b", "node_type": "concept", "label": "B", "snippet": "s"},
        ],
        domain_edges=[{"source_key": "a", "target_key": "b", "relation": "BRIDGES_GAP"}],
    ).normalized()
    assert delta.domain_edges == []
    assert delta.drops == {"not_emittable": 1}


def test_format_drops_has_no_candidate_text():
    from knowledge_graph.compiler import _format_drops

    assert _format_drops({}) == "-"
    assert _format_drops({"self_loop": 1, "no_citation": 2}) == "no_citation=2,self_loop=1"


def test_compiler_generated_gap_edges_still_use_bridges_gap():
    from knowledge_graph import compiler

    assert compiler._GAP_RELATION == "BRIDGES_GAP"


# -- prompt generated from the registry ---------------------------------------


def test_prompt_lists_emittable_types_and_relations_only():
    for spec in kg_types.NODE_TYPES:
        quoted = f"'{spec.name}'"
        if spec.emittable:
            assert quoted in EXTRACTOR_SYSTEM_PROMPT, spec.name
    for rel in kg_types.RELATIONS:
        if rel.name == "ABOUT":  # also plain English in the prompt ("ABOUT the user")
            assert "ABOUT edge" not in EXTRACTOR_SYSTEM_PROMPT
            continue
        present = re.search(rf"\b{rel.name}\b", EXTRACTOR_SYSTEM_PROMPT) is not None
        assert present == rel.emittable, rel.name
    assert "'proposal'" not in EXTRACTOR_SYSTEM_PROMPT


def test_schema_descriptions_list_emittable_only():
    desc = " ".join(
        f.description or ""
        for model in (GraphDelta.model_fields,)
        for f in model.values()
    )
    desc += " ".join(
        f.description or ""
        for cls in (
            __import__("knowledge_graph.schema", fromlist=["x"]).NodeCandidate,
            __import__("knowledge_graph.schema", fromlist=["x"]).EdgeCandidate,
        )
        for f in cls.model_fields.values()
    )
    for rel in kg_types.RELATIONS:
        if rel.name == "ABOUT":  # plain English in the subject_name description
            continue
        assert (rel.name in desc) == rel.emittable, rel.name
    for spec in kg_types.NODE_TYPES:
        if spec.emittable:
            assert f"'{spec.name}'" in desc


# -- docs ----------------------------------------------------------------------


def test_docs_table_lists_every_registry_type_and_relation():
    doc = (AGENT_DIR / "docs/knowledge_graph/knowledge_graph.md").read_text()
    begin, end = doc.index(kg_types.DOCS_BEGIN), doc.index(kg_types.DOCS_END)
    table = doc[begin:end]
    for s in kg_types.NODE_TYPES:
        assert f"| `{s.namespace}` | `{s.name}` |" in table, (s.namespace, s.name)
    for r in kg_types.RELATIONS:
        assert f"| `{r.namespace}` | `{r.name}` |" in table, (r.namespace, r.name)
    assert table.endswith("\n") and kg_types.render_docs_tables() in table


# -- store SQL literals and web UI ----------------------------------------------


def test_store_sql_literals_match_registry():
    src = (AGENT_DIR / "src/knowledge_graph/store.py").read_text()
    emittable = ", ".join(f"'{t}'" for t in kg_types.node_type_names("domain", emittable=True))
    assert src.count(f"node_type IN ({emittable})") == 2
    assert f"relation = '{kg_types.relation_spec('domain', 'BRIDGES_GAP').name}'" in src
    assert "p.node_type = 'proposal'" in src


def test_web_ui_known_types_consistent_with_registry():
    js = AGENT_DIR.parent / "web_ui/src/utils/brain.js"
    if not js.exists():
        pytest.skip("web_ui not present")
    body = re.search(r"KNOWN_TYPES\s*=\s*\{(.*?)\}\s*;", js.read_text(), re.S).group(1)
    for ns, items in re.findall(r"(\w+)\s*:\s*\[(.*?)\]", body, re.S):
        types = re.findall(r"'([^']+)'", items)
        assert set(types) <= set(kg_types.node_type_names(ns)), (ns, types)


def test_registry_text_has_no_template_braces():
    """Names and descriptions are interpolated into a ChatPromptTemplate."""
    for spec in (*kg_types.NODE_TYPES, *kg_types.RELATIONS):
        text = f"{spec.name} {spec.description}"
        assert "{" not in text and "}" not in text, spec.name
