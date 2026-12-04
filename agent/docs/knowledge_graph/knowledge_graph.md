# Knowledge MCP Server

`src/tools/knowledge/server.py` is the `knowledge` MCP server. It exposes
tasks, workflows, thinking patterns and read-only search over the compiled
knowledge graph.

The agent cannot write to the knowledge graph. Its contents are compiled in the
background from past conversations and research. Items of type `proposal` are
generated hypotheses, not verified facts.

## Tools

| Group | Tools |
|-------|-------|
| Knowledge (read-only) | `search_knowledge`, `get_knowledge_node` |
| Tasks | `add_task`, `list_tasks`, `get_task`, `delete_task`, `update_task`, `get_task_stats` |
| Workflows | `save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow` |
| Thinking | `create_thinking_pattern`, `apply_sequential_thinking`, `get_thinking_patterns`, `save_problem_solution` |

- `search_knowledge(query, top_k=5)` embeds the query and returns the closest
  items in the shared (domain) knowledge, each with label, type, summary,
  similarity, source URLs, whether it is a generated proposal, and its
  neighbouring items.
- `get_knowledge_node(node_id)` returns one item by UUID. Per-user (persona)
  data is never returned by this server.

## Prompts

`ask`, `deep_dive`, `solve_problem`, `make_plan`, `execute_plan`,
`execute_workflow`, `create_new_task`, `report_issue`, `request_feature`.

## Resources

- `knowledge://workflows`
- `knowledge://workflow/{workflow_name}`
- `knowledge://thinking-patterns`
- `knowledge://plans`

For how the knowledge is produced, stored and used, see [two_tier_memory.md](../architecture/two_tier_memory.md).
