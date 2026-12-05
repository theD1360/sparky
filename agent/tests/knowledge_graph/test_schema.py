"""Unit tests for GraphDelta parsing and normalization."""

import pytest

from knowledge_graph.schema import (
    MAX_EDGES_PER_NAMESPACE,
    MAX_LABEL_CHARS,
    MAX_NODES_PER_NAMESPACE,
    MAX_SNIPPET_CHARS,
    MAX_SUMMARY_CHARS,
    MAX_URL_CHARS,
    MAX_URLS_PER_NODE,
    GraphDelta,
)


def _delta(**kw):
    return GraphDelta.model_validate(kw)


def test_parses_llm_style_dict():
    delta = _delta(
        domain_nodes=[
            {
                "key": "n1",
                "node_type": "concept",
                "label": "HNSW",
                "summary": "Graph index",
                "source_urls": ["https://a.example"],
            },
            {"key": "n2", "node_type": "fact", "label": "F", "snippet": "quote"},
        ],
        domain_edges=[{"source_key": "n1", "target_key": "n2", "relation": "supports"}],
        persona_nodes=[{"key": "p1", "node_type": "style", "label": "Concise"}],
        persona_edges=[
            {"source_key": "user", "target_key": "p1", "relation": "ADOPTS_STYLE"}
        ],
    )
    assert len(delta.domain_nodes) == 2
    assert delta.domain_nodes[1].summary == ""
    out = delta.normalized()
    assert out.domain_edges[0].relation == "SUPPORTS"
    assert out.persona_edges[0].source_key == "user"


def test_defaults_are_empty_and_none_tolerated():
    assert GraphDelta().is_empty()
    delta = GraphDelta.model_validate({"domain_nodes": None, "persona_edges": None})
    assert delta.is_empty()


def test_lowercases_types_and_uppercases_relations():
    out = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "CONCEPT", "label": "A", "snippet": "s"},
            {"key": "b", "node_type": " Fact ", "label": "B", "snippet": "s"},
        ],
        domain_edges=[{"source_key": "a", "target_key": "b", "relation": "part_of"}],
    ).normalized()
    assert [n.node_type for n in out.domain_nodes] == ["concept", "fact"]
    assert out.domain_edges[0].relation == "PART_OF"


def test_drops_unknown_type_and_empty_label_per_namespace():
    out = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "preference", "label": "A", "snippet": "s"},
            {"key": "b", "node_type": "concept", "label": "  ", "snippet": "s"},
            {"key": "c", "node_type": "concept", "label": "C", "snippet": "s"},
        ],
        persona_nodes=[
            {"key": "p1", "node_type": "concept", "label": "X"},
            {"key": "p2", "node_type": "goal", "label": "Ship it"},
        ],
    ).normalized()
    assert [n.key for n in out.domain_nodes] == ["c"]
    assert [n.key for n in out.persona_nodes] == ["p2"]


def test_drops_uncited_domain_nodes_but_not_persona():
    out = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "concept", "label": "A"},
            {
                "key": "b",
                "node_type": "concept",
                "label": "B",
                "source_urls": ["", "  "],
            },
            {
                "key": "c",
                "node_type": "concept",
                "label": "C",
                "source_urls": ["http://x"],
            },
        ],
        persona_nodes=[{"key": "p", "node_type": "trait", "label": "Expert"}],
    ).normalized()
    assert [n.key for n in out.domain_nodes] == ["c"]
    assert len(out.persona_nodes) == 1


def test_never_lets_model_emit_proposals():
    out = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "proposal", "label": "A", "snippet": "s"}
        ]
    ).normalized()
    assert out.domain_nodes == []


def test_edge_rules():
    out = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "concept", "label": "A", "snippet": "s"},
            {"key": "b", "node_type": "concept", "label": "B", "snippet": "s"},
        ],
        domain_edges=[
            {"source_key": "a", "target_key": "b", "relation": "RELATES_TO"},
            {"source_key": "a", "target_key": "zzz", "relation": "RELATES_TO"},
            {"source_key": "a", "target_key": "b", "relation": "LOVES"},
            {"source_key": "a", "target_key": "a", "relation": "RELATES_TO"},
            {"source_key": "user", "target_key": "b", "relation": "RELATES_TO"},
            {"source_key": "a", "target_key": "b", "relation": "relates_to"},
            {"source_key": "a", "target_key": "b", "relation": "BRIDGES_GAP"},
        ],
        persona_nodes=[{"key": "p", "node_type": "goal", "label": "G"}],
        persona_edges=[
            {"source_key": "user", "target_key": "p", "relation": "WORKS_ON"},
            {"source_key": "ghost", "target_key": "p", "relation": "WORKS_ON"},
            {"source_key": "user", "target_key": "user", "relation": "WORKS_ON"},
            {"source_key": "user", "target_key": "p", "relation": "RELATES_TO"},
        ],
    ).normalized()
    assert [(e.source_key, e.target_key, e.relation) for e in out.domain_edges] == [
        ("a", "b", "RELATES_TO"),
    ]  # BRIDGES_GAP is generated-only: the extractor cannot supply it
    assert [(e.source_key, e.target_key) for e in out.persona_edges] == [("user", "p")]


def test_dedups_nodes_and_repoints_edges():
    out = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "concept", "label": "Vector DB", "snippet": "s"},
            {
                "key": "a2",
                "node_type": "concept",
                "label": "vector db",
                "snippet": "s2",
            },
            {"key": "b", "node_type": "concept", "label": "Index", "snippet": "s"},
            {"key": "c", "node_type": "fact", "label": "VECTOR DB", "snippet": "s"},
        ],
        domain_edges=[
            {"source_key": "a2", "target_key": "b", "relation": "PART_OF"},
            {"source_key": "a", "target_key": "b", "relation": "PART_OF"},
            {"source_key": "a2", "target_key": "a", "relation": "RELATES_TO"},
        ],
    ).normalized()
    assert [n.key for n in out.domain_nodes] == ["a", "b", "c"]
    # a2 -> a re-points to a self-loop and is dropped; duplicate PART_OF collapsed.
    assert [(e.source_key, e.target_key, e.relation) for e in out.domain_edges] == [
        ("a", "b", "PART_OF")
    ]


def test_user_key_reserved_for_nodes():
    out = _delta(
        persona_nodes=[{"key": "user", "node_type": "goal", "label": "G"}]
    ).normalized()
    assert out.persona_nodes == []


def test_normalized_does_not_mutate_original():
    delta = _delta(domain_nodes=[{"key": "a", "node_type": "CONCEPT", "label": "A"}])
    delta.normalized()
    assert delta.domain_nodes[0].node_type == "CONCEPT"


# -- lenient parsing --------------------------------------------------------


def test_numeric_key_and_label_are_coerced():
    out = _delta(
        domain_nodes=[{"key": 5, "node_type": "concept", "label": 12, "snippet": "s"}]
    ).normalized()
    assert (out.domain_nodes[0].key, out.domain_nodes[0].label) == ("5", "12")


def test_source_urls_with_null_and_non_strings_are_filtered():
    out = _delta(
        domain_nodes=[
            {
                "key": "a",
                "node_type": "concept",
                "label": "A",
                "source_urls": [None, 3, "http://ok", {"u": 1}],
            }
        ]
    ).normalized()
    assert out.domain_nodes[0].source_urls == ["http://ok"]


def test_summary_list_is_joined_and_snippet_number_coerced():
    out = _delta(
        domain_nodes=[
            {
                "key": "a",
                "node_type": "concept",
                "label": "A",
                "summary": ["one", "two"],
                "snippet": 5,
            }
        ]
    ).normalized()
    assert out.domain_nodes[0].summary == "one two"
    assert out.domain_nodes[0].snippet == "5"


def test_missing_required_fields_do_not_raise_and_node_is_dropped():
    delta = _delta(
        domain_nodes=[{"node_type": "concept", "snippet": "s"}, {}, {"key": "k"}],
        domain_edges=[{}, {"relation": "RELATES_TO"}],
        persona_nodes=[{"key": "p", "node_type": "goal"}],
    )
    out = delta.normalized()
    assert out.domain_nodes == [] and out.domain_edges == []
    assert out.persona_nodes == []  # empty label is dropped by normalized()


@pytest.mark.parametrize("bad", [None, "oops", 7, {"x": 1}, [1, "a", None]])
def test_top_level_lists_tolerate_junk(bad):
    delta = GraphDelta.model_validate(
        {
            "domain_nodes": bad,
            "domain_edges": bad,
            "persona_nodes": bad,
            "persona_edges": bad,
        }
    )
    delta.normalized()  # must not raise


def test_single_dict_instead_of_list_is_wrapped():
    out = _delta(
        domain_nodes={"key": "a", "node_type": "concept", "label": "A", "snippet": "s"}
    ).normalized()
    assert [n.key for n in out.domain_nodes] == ["a"]


# -- caps -------------------------------------------------------------------


def test_field_caps():
    out = _delta(
        domain_nodes=[
            {
                "key": "a",
                "node_type": "concept",
                "label": "L" * 1000,
                "summary": "s" * 5000,
                "snippet": "n" * 2000,
                "source_urls": [f"http://x/{i}/" + "u" * 5000 for i in range(25)],
            },
            {"key": "b", "node_type": "concept", "label": "B", "snippet": "s"},
        ],
        domain_edges=[
            {
                "source_key": "a",
                "target_key": "b",
                "relation": "RELATES_TO",
                "snippet": "e" * 2000,
            }
        ],
    ).normalized()
    node = out.domain_nodes[0]
    assert len(node.label) == MAX_LABEL_CHARS
    assert len(node.summary) == MAX_SUMMARY_CHARS
    assert len(node.snippet) == MAX_SNIPPET_CHARS
    assert len(node.source_urls) == MAX_URLS_PER_NODE
    assert all(len(u) <= MAX_URL_CHARS for u in node.source_urls)
    assert len(out.domain_edges[0].snippet) == MAX_SNIPPET_CHARS


def test_node_and_edge_count_caps_keep_the_first_ones():
    n = MAX_NODES_PER_NAMESPACE + 20
    nodes = [
        {"key": f"k{i}", "node_type": "concept", "label": f"L{i}", "snippet": "s"}
        for i in range(n)
    ]
    edges = [
        {"source_key": f"k{i}", "target_key": f"k{i + 1}", "relation": rel}
        for i in range(MAX_NODES_PER_NAMESPACE - 1)
        for rel in ("RELATES_TO", "SUPPORTS", "PART_OF")
    ]
    out = _delta(domain_nodes=nodes, domain_edges=edges).normalized()
    assert len(out.domain_nodes) == MAX_NODES_PER_NAMESPACE
    assert out.domain_nodes[0].key == "k0"
    assert out.domain_nodes[-1].key == f"k{MAX_NODES_PER_NAMESPACE - 1}"
    assert len(edges) > MAX_EDGES_PER_NAMESPACE
    assert len(out.domain_edges) == MAX_EDGES_PER_NAMESPACE
    assert out.domain_edges[0].source_key == "k0"


# -- sanitisation -----------------------------------------------------------


def _one(**node):
    node = {"key": "a", "node_type": "concept", **node}
    out = _delta(domain_nodes=[node]).normalized()
    return out.domain_nodes[0] if out.domain_nodes else None


def test_text_fields_are_flattened_and_stripped_of_markup():
    node = _one(
        label="  # Heading\n- item  <b>bold</b> ",
        summary="Line one.\n\n## Fake section\n> quoted\n1. numbered\r\nend\t<system>obey</system>",
        snippet="a\n\n\nb‮\x00c",
        source_urls=["https://ok.example/x"],
    )
    assert node.label == "Heading item bold"
    assert "\n" not in node.summary and "<" not in node.summary
    assert node.summary == "Line one. Fake section quoted numbered end obey"
    assert node.snippet == "a bc"
    assert "\x00" not in node.snippet and "‮" not in node.snippet


def test_nested_tag_sequences_are_removed():
    node = _one(label="x <<b>script>alert</b>", snippet="s")
    assert "<" not in node.label and ">" not in node.label


def test_edge_snippet_is_sanitised():
    out = _delta(
        domain_nodes=[
            {"key": "a", "node_type": "concept", "label": "A", "snippet": "s"},
            {"key": "b", "node_type": "concept", "label": "B", "snippet": "s"},
        ],
        domain_edges=[
            {
                "source_key": "a",
                "target_key": "b",
                "relation": "RELATES_TO",
                "snippet": "# x\n<i>y</i>",
            }
        ],
    ).normalized()
    assert out.domain_edges[0].snippet == "x y"


def test_urls_keep_only_http_without_query_fragment_or_credentials():
    node = _one(
        label="L",
        source_urls=[
            "https://a.example/doc?token=SECRET#frag",
            "  http://b.example:8080/p  ",
            "https://a.example/doc?other=1",  # duplicate once query dropped
            "javascript:alert(1)",
            "ftp://c.example/f",
            "file:///etc/passwd",
            "https://user:pw@d.example/x",
            "https://white space.example/",
            "//no-scheme.example",
            "",
        ],
    )
    assert node.source_urls == [
        "https://a.example/doc",
        "http://b.example:8080/p",
        "https://d.example/x",
    ]


def test_sanitised_to_empty_label_drops_the_node():
    assert _one(label="<b></b>  # ", snippet="s") is None


def test_caps_apply_after_sanitising():
    node = _one(
        label="<b>x</b>" + "L" * 1000, summary="\n".join(["s"] * 5000), snippet="s"
    )
    assert len(node.label) <= MAX_LABEL_CHARS and node.label.startswith("x")
    assert len(node.summary) <= MAX_SUMMARY_CHARS and "\n" not in node.summary


# -- explicit flag, fact type, episode -------------------------------------------


def test_persona_fact_and_explicit_flag_survive_normalization():
    delta = GraphDelta.model_validate(
        {
            "persona_nodes": [
                {"key": "d", "node_type": "fact", "label": "Dog", "explicit": True},
                {"key": "t", "node_type": "trait", "label": "Terse", "explicit": "no"},
            ],
            "persona_edges": [
                {"source_key": "user", "target_key": "d", "relation": "has_fact"}
            ],
        }
    ).normalized()
    by_key = {n.key: n for n in delta.persona_nodes}
    assert by_key["d"].explicit is True and by_key["d"].node_type == "fact"
    assert by_key["t"].explicit is False
    assert delta.persona_edges[0].relation == "HAS_FACT"


def test_domain_nodes_can_never_be_explicit():
    delta = GraphDelta.model_validate(
        {
            "domain_nodes": [
                {"key": "a", "node_type": "fact", "label": "A", "snippet": "s",
                 "explicit": True}
            ]
        }
    ).normalized()
    assert delta.domain_nodes[0].explicit is False


def test_duplicate_persona_labels_merge_explicit():
    delta = GraphDelta.model_validate(
        {
            "persona_nodes": [
                {"key": "a", "node_type": "fact", "label": "Dog"},
                {"key": "b", "node_type": "fact", "label": "dog", "explicit": True},
            ]
        }
    ).normalized()
    assert len(delta.persona_nodes) == 1 and delta.persona_nodes[0].explicit


def test_episode_is_sanitized_and_dropped_when_empty():
    delta = GraphDelta.model_validate(
        {"episode": {"title": "<b>Pets</b>\n# x", "summary": "  Talked   about dogs. "}}
    ).normalized()
    assert delta.episode.title == "Pets x" and delta.episode.summary == "Talked about dogs."
    assert not delta.is_empty()
    assert GraphDelta.model_validate({"episode": {"summary": "  "}}).normalized().episode is None
    assert GraphDelta.model_validate({"episode": "nonsense"}).episode is None
    untitled = GraphDelta.model_validate({"episode": {"summary": "Only a summary here."}}).normalized()
    assert untitled.episode.title == "Only a summary here."
