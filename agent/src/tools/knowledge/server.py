"""MCP server for tasks, workflows, thinking patterns and read-only knowledge search.

Tools:
- Tasks: add_task, list_tasks, get_task, delete_task, update_task, get_task_stats
- Workflows: save_workflow, list_workflows, get_workflow, delete_workflow
- Thinking: create_thinking_pattern, apply_sequential_thinking,
  get_thinking_patterns, save_problem_solution
- Knowledge (read-only): search_knowledge, get_knowledge_node

The knowledge graph (kg_nodes/kg_edges) is written only by the background graph
compiler from past conversations and research. This server can read the shared
"domain" namespace but cannot modify it, and never exposes per-user "persona"
data.

PROMPTS (guidance templates):
- ask, deep_dive: Answer questions / explore a topic using search_knowledge
- solve_problem, make_plan, execute_plan: Structured problem solving and planning
- execute_workflow: Run stored workflows
- create_new_task, report_issue, request_feature: Queue work through add_task

RESOURCES (direct read-only access):
- knowledge://workflows - List workflows
- knowledge://workflow/{name} - Workflow definition
- knowledge://thinking-patterns - Available thinking patterns
- knowledge://plans - List plan files from plans/ directory
"""

import asyncio
import json
import logging
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from mcp.server.fastmcp import FastMCP

from database.database import DatabaseManager, get_database_manager
from database.embeddings import EmbeddingManager
from database.repository import KnowledgeRepository
from knowledge_graph.store import KGStore
from models import MCPResponse
from sparky.task_queue import TaskQueue

# SQLAlchemyError removed as it's no longer used in fastMCP version


logger = logging.getLogger(__name__)

# ============================================================================
# SECTION 0: DATABASE CONFIGURATION
# ============================================================================

# Database configuration will be loaded in _load_graph() to ensure environment variables are available


# ============================================================================
# SECTION 1: SERVER STATE & INITIALIZATION
# ============================================================================

# Initialize the FastMCP server
mcp = FastMCP("knowledge-graph-tools")

# Global state
_db_manager: Optional[DatabaseManager] = None
_kb_repository: Optional[KnowledgeRepository] = None


async def _load_graph():
    """Load or initialize database using KnowledgeRepository."""
    global _kb_repository, _db_manager  # pylint: disable=global-statement

    # Get database URL from environment (required for PostgreSQL)
    db_url = os.getenv("SPARKY_DB_URL")
    if not db_url:
        raise RuntimeError(
            "SPARKY_DB_URL environment variable is required for database connection"
        )

    # Mask password in log for security
    safe_db_url = db_url.split("@")[-1] if "@" in db_url else db_url[:50]
    logger.info(f"Connecting to PostgreSQL database: ...@{safe_db_url}")

    _db_manager = get_database_manager(db_url=db_url)
    await _db_manager.connect()  # Connect to database first

    # Create or connect to database using repository
    _kb_repository = KnowledgeRepository(_db_manager)

    # Get graph statistics
    stats = await _kb_repository.get_graph_stats()
    node_count = stats["total_nodes"]
    edge_count = stats["total_edges"]

    if node_count == 0:
        logger.warning(
            "Empty database detected. Run 'sparky db migrate' to initialize schema and seed bot identity data."
        )
    else:
        logger.debug(
            "Connected to database: %d nodes, %d edges",
            node_count,
            edge_count,
        )


# ============================================================================
# SECTION 6: FASTMCP TOOL DEFINITIONS
# ============================================================================


# ============================================================================
# SECTION 6.1: READ-ONLY KNOWLEDGE SEARCH
# ============================================================================


def _format_search_result(node: dict) -> dict:
    """Shape one KGStore.domain_context() row for the model."""
    provenance = node.get("provenance") or {}
    return {
        "id": str(node["id"]),
        "label": node.get("label"),
        "type": node.get("node_type"),
        "summary": node.get("summary") or "",
        "similarity": round(float(node.get("similarity") or 0.0), 4),
        "source_urls": list(provenance.get("source_urls") or []),
        "is_proposal": bool(provenance.get("generated")),
        "neighbors": [
            {
                "relation": n.get("relation"),
                "direction": n.get("direction"),
                "type": n.get("node_type"),
                "label": n.get("label"),
                "summary": n.get("summary") or "",
            }
            for n in node.get("neighbors") or []
        ],
    }


@mcp.tool()
async def search_knowledge(query: str, top_k: int = 5) -> dict:
    """
    Search the shared knowledge graph by meaning. This knowledge is compiled in
    the background from past conversations and research; it is read-only (you
    cannot add or change it with any tool). Results with is_proposal=true are
    generated proposals: unverified hypotheses, not established facts.
    Args:
        query: Natural language description of what you want to know.
        top_k: Maximum number of results (1-20, default 5).
    Returns:
        A dictionary whose result is a list of matches, each with id, label, type,
        summary, similarity, source_urls, is_proposal and related neighbors.
    """
    if not _db_manager:
        return MCPResponse.error("Database not initialized").to_dict()

    if not query or not query.strip():
        return MCPResponse.error("Query cannot be empty.").to_dict()

    try:
        top_k = max(1, min(int(top_k), 20))
        embedding = await asyncio.to_thread(
            EmbeddingManager.get_instance().embed_text, query
        )
        if embedding is None or len(embedding) == 0 or not any(embedding):
            return MCPResponse.error(
                "Could not embed the query (embedding service unavailable); "
                "knowledge search is temporarily unavailable."
            ).to_dict()

        nodes = await KGStore(_db_manager).domain_context(embedding, k=top_k)
        results = [_format_search_result(n) for n in nodes]
        return MCPResponse.success(
            result=results,
            message=f"Found {len(results)} knowledge items for '{query}'",
        ).to_dict()
    except Exception as e:
        logger.error("Error searching knowledge: %s", e, exc_info=True)
        return MCPResponse.error(f"Knowledge search failed: {str(e)}").to_dict()


@mcp.tool()
async def get_knowledge_node(node_id: str) -> dict:
    """
    Get one item from the shared knowledge graph by its ID (as returned by
    search_knowledge). This knowledge is compiled in the background from past
    conversations and research; it is read-only. Items of type proposal are
    unverified hypotheses.
    Args:
        node_id: The UUID of the knowledge node.
    Returns:
        A dictionary containing the node (id, label, type, summary, source_urls,
        is_proposal, timestamps), or an error if it does not exist.
    """
    if not _db_manager:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        parsed_id = uuid.UUID(str(node_id).strip())
    except (ValueError, AttributeError, TypeError):
        return MCPResponse.error(
            f"Invalid node ID '{node_id}': expected a UUID"
        ).to_dict()

    try:
        node = await KGStore(_db_manager).get_node(parsed_id)
        # Persona data is per-user; this server does not know the user.
        if not node or str(node.get("namespace")) != "domain" or node.get("user_id"):
            return MCPResponse.error(f"Knowledge node '{node_id}' not found").to_dict()

        provenance = node.get("provenance") or {}
        result = {
            "id": str(node["id"]),
            "label": node.get("label"),
            "type": node.get("node_type"),
            "summary": node.get("summary") or "",
            "source_urls": list(provenance.get("source_urls") or []),
            "is_proposal": bool(provenance.get("generated")),
            "created_at": (
                node["created_at"].isoformat() if node.get("created_at") else None
            ),
            "updated_at": (
                node["updated_at"].isoformat() if node.get("updated_at") else None
            ),
        }
        return MCPResponse.success(
            result=result, message=f"Retrieved knowledge node '{node_id}'"
        ).to_dict()
    except Exception as e:
        logger.error("Error getting knowledge node: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to get knowledge node: {str(e)}").to_dict()


@mcp.prompt()
def ask(question: str) -> str:
    """Asks the agent a question, leveraging its compiled knowledge for context."""
    return f"""You are being asked to answer the following question. Use the shared knowledge graph where it helps, and be honest about what it does and does not contain.

QUESTION: {question}

APPROACH:

1. **Understand the Question**
   - Break down what is being asked and identify the key concepts or entities.

2. **Search the Knowledge Graph**
   - Use `search_knowledge` with natural language queries; try several phrasings and related topics.
   - Use `get_knowledge_node` to read a specific item by ID.
   - The graph is compiled in the background from past conversations and research. It is read-only: you cannot write to it directly.
   - Items marked as proposals are unverified hypotheses, not facts.

3. **Synthesize and Answer**
   - Combine what you found with your other tools as needed.
   - Cite the items you relied on (labels and source URLs) and state your confidence.
   - If the graph does not hold enough information, say what is missing.

IMPORTANT: Actually search before answering. Do not just speculate."""


@mcp.prompt()
def create_new_task(task_description: str) -> str:
    """Creates a new task in the task queue, gathering additional context."""
    return f"""I need to create a new task with the following description: {task_description}.

Before creating the task, I need to gather some additional information:

1.  What is the intended purpose of this task? What goal does it achieve?
2.  Are there any specific details or context that would be helpful for the agent to know when working on this task?

Use the `add_task` tool to create the task, including the purpose and details in the metadata.
"""


@mcp.tool()
async def add_task(instruction: str, metadata: dict = None) -> dict:
    """
    Add a new task to the task queue. This schedules a task to be worked by the background task agent.
    Args:
        instruction: The instruction for the task.
        metadata: The metadata for the task.
    Returns:
        A dictionary containing the task.
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    # Validate instruction is not empty
    if not instruction or not instruction.strip():
        return MCPResponse.error(
            "Task instruction cannot be empty. Please provide a valid instruction."
        ).to_dict()

    try:
        from commands.enqueue import enqueue_agent_task

        task = await enqueue_agent_task(
            instruction=instruction,
            metadata=metadata,
            task_queue=TaskQueue(_kb_repository),
        )
        return MCPResponse.success(
            result=task, message=f"Successfully created task '{task['id']}'"
        ).to_dict()
    except Exception as e:
        logger.error("Error creating task: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to create task: {str(e)}").to_dict()


@mcp.tool()
async def list_tasks(limit: int = 50, offset: int = 0) -> dict:
    """
    List all tasks in the task queue. This is useful for monitoring the task queue and seeing what tasks are pending, in progress, completed, or failed.
    Args:
        limit: Maximum number of tasks to return
        offset: Number of tasks to skip
    Returns:
        A dictionary containing the tasks.
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        task_queue = TaskQueue(_kb_repository)

        # Get total count for pagination
        total_count = await task_queue.get_tasks_count()

        # Get paginated results
        tasks = await task_queue.get_all_tasks(limit=limit, offset=offset)

        return MCPResponse.paginated_success(
            result=tasks,
            offset=offset,
            limit=limit,
            total_count=total_count,
            message=f"Successfully listed {len(tasks)} tasks (total: {total_count})",
        ).to_dict()
    except Exception as e:
        logger.error("Error listing tasks: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to list tasks: {str(e)}").to_dict()


@mcp.tool()
async def get_task(task_id: str) -> dict:
    """
    Get a task by its ID. This is useful for getting the details of a specific task.
    Args:
        task_id: The ID of the task.
    Returns:
        A dictionary containing the task.
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        task_queue = TaskQueue(_kb_repository)
        task = await task_queue.get_task(task_id)
        return MCPResponse.success(
            result=task, message=f"Successfully retrieved task '{task_id}'"
        ).to_dict()
    except Exception as e:
        logger.error("Error getting task: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to get task: {str(e)}").to_dict()


@mcp.tool()
async def delete_task(task_id: str) -> dict:
    """
    Delete a task from the task queue. This is useful for removing a task from the queue if it is no longer needed.
    Args:
        task_id: The ID of the task.
    Returns:
        A dictionary containing the task.
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        task_queue = TaskQueue(_kb_repository)
        await task_queue.delete_task(task_id)
        return MCPResponse.success(
            message=f"Successfully deleted task '{task_id}'"
        ).to_dict()
    except Exception as e:
        logger.error("Error deleting task: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to delete task: {str(e)}").to_dict()


@mcp.tool()
async def update_task(
    task_id: str, status: str, response: str = None, error: str = None
) -> dict:
    """
    Update the status of a task. This is useful for updating the status of a task if it is no longer needed.
    Args:
        task_id: The ID of the task.
        status: The status of the task.
        response: The response of the task.
        error: The error of the task.
    Returns:
        A dictionary containing the task.
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        task_queue = TaskQueue(_kb_repository)
        await task_queue.update_task_status(task_id, status, response, error)
        return MCPResponse.success(
            message=f"Successfully updated task '{task_id}'"
        ).to_dict()
    except Exception as e:
        logger.error("Error updating task: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to update task: {str(e)}").to_dict()


@mcp.tool()
async def get_task_stats() -> dict:
    """Get statistics about the task queue. This is useful for monitoring the task queue and seeing what tasks are pending, in progress, completed, or failed."""
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        task_queue = TaskQueue(_kb_repository)
        stats = await task_queue.get_task_stats()
        return MCPResponse.success(
            result=stats, message="Successfully got task stats"
        ).to_dict()
    except Exception as e:
        logger.error("Error getting task stats: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to get task stats: {str(e)}").to_dict()


# ============================================================================
# SECTION 6.5: WORKFLOW MANAGEMENT TOOLS
# ============================================================================


@mcp.tool()
async def save_workflow(
    name: str, description: str, steps: List[dict], version: int = None
) -> dict:
    """Save or update a workflow definition as a versioned graph node.

    Workflows are sequential tool execution patterns that can be reused. Each save
    creates a new version, allowing you to track workflow evolution over time.

    Args:
        name: Unique workflow name (e.g., "analyze_codebase", "deploy_feature")
        description: What the workflow does and when to use it
        steps: List of workflow steps, each with: tool_name, args (dict), output_key (optional)
        version: Specific version number (auto-increments if None)

    Returns:
        The created workflow node with version info
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        # Validate steps structure
        if not isinstance(steps, list) or not steps:
            return MCPResponse.error(
                "steps must be a non-empty list of step definitions"
            ).to_dict()

        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                return MCPResponse.error(f"Step {i + 1} must be a dictionary").to_dict()
            if "tool_name" not in step:
                return MCPResponse.error(
                    f"Step {i + 1} missing required 'tool_name' field"
                ).to_dict()
            if "args" in step and not isinstance(step["args"], dict):
                return MCPResponse.error(
                    f"Step {i + 1} 'args' must be a dictionary"
                ).to_dict()

        # Save workflow using repository
        node = await _kb_repository.save_workflow(
            name=name, description=description, steps=steps, version=version
        )

        result = node.to_dict()
        return MCPResponse.success(
            result=result,
            message=f"Saved workflow '{name}' version {result['properties']['version']}",
        ).to_dict()
    except Exception as e:
        logger.error("Error saving workflow: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to save workflow: {str(e)}").to_dict()


# Note: Workflow execution happens in the bot, not in the knowledge server
# The bot has access to the toolchain and can execute tools
# This server only handles workflow storage/retrieval and tracking


@mcp.tool()
async def list_workflows(
    include_versions: bool = False, limit: int = 50, offset: int = 0
) -> dict:
    """List all available workflows.

    Args:
        include_versions: If True, return all versions; if False, only latest version of each
        limit: Maximum number of workflows to return
        offset: Number of workflows to skip

    Returns:
        List of workflow definitions with names, versions, and usage stats
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        # Get total count for pagination
        total_count = await _kb_repository.get_workflows_count(
            include_versions=include_versions
        )

        # Get paginated results
        workflows = await _kb_repository.list_workflows(
            include_versions=include_versions, limit=limit, offset=offset
        )

        if not workflows and offset == 0:
            return MCPResponse.empty("No workflows found").to_dict()

        result = []
        for workflow in workflows:
            props = workflow.properties or {}
            result.append(
                {
                    "name": props.get("name"),
                    "version": props.get("version"),
                    "description": workflow.content or "",
                    "steps_count": len(json.loads(props.get("steps", "[]"))),
                    "execution_count": props.get("execution_count", 0),
                    "success_count": props.get("success_count", 0),
                    "failure_count": props.get("failure_count", 0),
                    "created_at": (
                        workflow.created_at.isoformat() if workflow.created_at else None
                    ),
                }
            )

        return MCPResponse.paginated_success(
            result=result,
            offset=offset,
            limit=limit,
            total_count=total_count,
            message=f"Found {len(result)} workflows (total: {total_count})",
        ).to_dict()
    except Exception as e:
        logger.error("Error listing workflows: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to list workflows: {str(e)}").to_dict()


@mcp.tool()
async def get_workflow(workflow_name: str, version: int = None) -> dict:
    """Get a workflow definition by name and optional version.

    Args:
        workflow_name: Name of the workflow
        version: Specific version (None = latest)

    Returns:
        Complete workflow definition including all steps
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        workflow = await _kb_repository.get_workflow(workflow_name, version)

        if not workflow:
            return MCPResponse.error(f"Workflow '{workflow_name}' not found").to_dict()

        props = workflow.properties or {}
        result = {
            "name": props.get("name"),
            "version": props.get("version"),
            "description": workflow.content or "",
            "steps": json.loads(props.get("steps", "[]")),
            "execution_count": props.get("execution_count", 0),
            "success_count": props.get("success_count", 0),
            "failure_count": props.get("failure_count", 0),
            "created_at": (
                workflow.created_at.isoformat() if workflow.created_at else None
            ),
            "updated_at": (
                workflow.updated_at.isoformat() if workflow.updated_at else None
            ),
        }

        return MCPResponse.success(result=result).to_dict()
    except Exception as e:
        logger.error("Error getting workflow: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to get workflow: {str(e)}").to_dict()


@mcp.tool()
async def delete_workflow(workflow_name: str, version: int = None) -> dict:
    """Delete a workflow and optionally specific versions.

    Args:
        workflow_name: Name of the workflow to delete
        version: Specific version to delete (None = delete all versions)

    Returns:
        Confirmation of deletion
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        deleted = await _kb_repository.delete_workflow(workflow_name, version)

        if not deleted:
            return MCPResponse.error(f"Workflow '{workflow_name}' not found").to_dict()

        if version:
            message = f"Deleted workflow '{workflow_name}' version {version}"
        else:
            message = f"Deleted all versions of workflow '{workflow_name}'"

        return MCPResponse.success(
            result={"workflow_name": workflow_name, "version": version},
            message=message,
        ).to_dict()
    except Exception as e:
        logger.error("Error deleting workflow: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to delete workflow: {str(e)}").to_dict()


# ============================================================================
# SECTION 6.6: SEQUENTIAL THINKING TOOLS
# ============================================================================


@mcp.tool()
async def create_thinking_pattern(
    name: str, description: str, steps: List[str], applicable_to: List[str]
) -> dict:
    """Store a reusable thinking pattern for problem-solving.

    Thinking patterns are structured approaches to reasoning that can be retrieved
    and applied to similar problems in the future.

    Args:
        name: Pattern name (e.g., "debugging_approach", "feature_planning")
        description: What the pattern is and when to use it
        steps: List of reasoning steps (strings)
        applicable_to: List of problem types this applies to

    Returns:
        The created thinking pattern node
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        # Validate inputs
        if not isinstance(steps, list) or not steps:
            return MCPResponse.error("steps must be a non-empty list").to_dict()
        if not isinstance(applicable_to, list):
            return MCPResponse.error("applicable_to must be a list").to_dict()

        # Save pattern using repository
        node = await _kb_repository.save_thinking_pattern(
            name=name, description=description, steps=steps, applicable_to=applicable_to
        )

        result = node.to_dict()
        return MCPResponse.success(
            result=result, message=f"Created thinking pattern '{name}'"
        ).to_dict()
    except Exception as e:
        logger.error("Error creating thinking pattern: %s", e, exc_info=True)
        return MCPResponse.error(
            f"Failed to create thinking pattern: {str(e)}"
        ).to_dict()


@mcp.tool()
async def apply_sequential_thinking(
    problem: str, context: str = None, session_id: str = None
) -> dict:
    """Break down a problem using learned thinking patterns.

    Searches the knowledge graph for similar past problems and thinking patterns,
    then generates a structured step-by-step approach based on successful past reasoning.

    Args:
        problem: The problem to solve
        context: Optional additional context
        session_id: Optional session ID to track this thinking session

    Returns:
        Generated reasoning steps and related patterns
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        # Search for similar problems and patterns
        search_query = f"{problem} {context or ''}"
        patterns = await _kb_repository.get_thinking_patterns(search_query, limit=3)

        # Generate steps based on patterns
        if patterns:
            # Use the top matching pattern
            top_pattern = patterns[0]
            pattern_props = top_pattern.properties or {}
            pattern_steps = json.loads(pattern_props.get("steps", "[]"))
            pattern_name = pattern_props.get("name")

            steps = [
                f"Based on '{pattern_name}' pattern:",
                *pattern_steps,
                "Apply these steps to your specific problem context.",
            ]
        else:
            # Generic problem-solving approach
            steps = [
                "1. Understand the problem - What exactly needs to be solved?",
                "2. Gather information - What do we know? What don't we know?",
                "3. Break it down - Can this be split into smaller sub-problems?",
                "4. Devise a plan - What approach should we take?",
                "5. Execute the plan - Implement the solution step by step",
                "6. Review and reflect - Did it work? What did we learn?",
            ]
            pattern_name = None

        # Create thinking session node if session_id provided
        if session_id:
            await _kb_repository.create_thinking_session(
                problem=problem,
                session_id=session_id,
                steps=steps,
                pattern_name=pattern_name,
            )

        result = {
            "problem": problem,
            "steps": steps,
            "pattern_used": pattern_name,
            "similar_patterns": [
                {
                    "name": p.properties.get("name"),
                    "description": p.content,
                    "applicable_to": json.loads(
                        p.properties.get("applicable_to", "[]")
                    ),
                }
                for p in patterns[:3]
            ],
        }

        return MCPResponse.success(
            result=result,
            message=f"Generated {len(steps)} reasoning steps for problem",
        ).to_dict()
    except Exception as e:
        logger.error("Error applying sequential thinking: %s", e, exc_info=True)
        return MCPResponse.error(
            f"Failed to apply sequential thinking: {str(e)}"
        ).to_dict()


@mcp.tool()
async def get_thinking_patterns(
    query: str, problem_type: str = None, limit: int = 5, offset: int = 0
) -> dict:
    """Retrieve thinking patterns similar to a query.

    Uses vector-based natural language search to find relevant reasoning patterns based
    on past successful problem-solving approaches.

    Args:
        query: Search query describing the type of problem
        problem_type: Optional filter by specific problem type
        limit: Maximum number of patterns to return
        offset: Number of patterns to skip

    Returns:
        List of matching thinking patterns with usage statistics
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        # Get extra patterns for total count
        all_patterns = await _kb_repository.get_thinking_patterns(
            query, problem_type, limit + offset + 20
        )
        total_count = len(all_patterns)

        # Get paginated patterns
        patterns = await _kb_repository.get_thinking_patterns(
            query, problem_type, limit, offset
        )

        if not patterns and offset == 0:
            return MCPResponse.empty("No thinking patterns found").to_dict()

        result = []
        for pattern in patterns:
            props = pattern.properties or {}
            result.append(
                {
                    "name": props.get("name"),
                    "description": pattern.content or "",
                    "steps": json.loads(props.get("steps", "[]")),
                    "applicable_to": json.loads(props.get("applicable_to", "[]")),
                    "usage_count": props.get("usage_count", 0),
                    "success_rate": props.get("success_rate", 0.0),
                }
            )

        return MCPResponse.paginated_success(
            result=result,
            offset=offset,
            limit=limit,
            total_count=total_count,
            message=f"Found {len(result)} thinking patterns (total: {total_count})",
        ).to_dict()
    except Exception as e:
        logger.error("Error getting thinking patterns: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to get thinking patterns: {str(e)}").to_dict()


@mcp.tool()
async def save_problem_solution(
    problem: str,
    approach_steps: List[str],
    outcome: str,
    lessons_learned: str,
    session_id: str = None,
) -> dict:
    """Store a successful problem-solving approach for future reference.

    Captures effective reasoning approaches so they can be retrieved and applied
    to similar problems in the future.

    Args:
        problem: The problem that was solved
        approach_steps: Steps taken to solve it (list of strings)
        outcome: The result/solution
        lessons_learned: Key insights and takeaways
        session_id: Optional session ID to link to

    Returns:
        The created problem solution node
    """
    if not _kb_repository:
        return MCPResponse.error("Database not initialized").to_dict()

    try:
        # Validate inputs
        if not isinstance(approach_steps, list) or not approach_steps:
            return MCPResponse.error(
                "approach_steps must be a non-empty list"
            ).to_dict()

        # Save solution using repository
        node = await _kb_repository.save_problem_solution(
            problem=problem,
            approach_steps=approach_steps,
            outcome=outcome,
            lessons_learned=lessons_learned,
            session_id=session_id,
        )

        result = node.to_dict()
        return MCPResponse.success(
            result=result, message="Saved problem solution for future reference"
        ).to_dict()
    except Exception as e:
        logger.error("Error saving problem solution: %s", e, exc_info=True)
        return MCPResponse.error(f"Failed to save problem solution: {str(e)}").to_dict()


# ============================================================================
# SECTION 6.7: PROMPTS FOR QUERY GUIDANCE
# ============================================================================


@mcp.prompt()
def deep_dive(concept_name: str) -> str:
    """Template for discovering what the knowledge graph knows about a topic."""
    return f"""I want to explore what I know about '{concept_name}'. Help me:

1. Use search_knowledge with natural language queries (try a few phrasings)
2. Use get_knowledge_node to read the full details of promising results
3. Follow the neighbors listed on each result to find related concepts
4. Summarize what is known and what gaps exist

The knowledge graph is compiled in the background and is read-only: you cannot write to it directly. Items marked as proposals are unverified hypotheses."""


@mcp.prompt()
def solve_problem(problem_description: str) -> str:
    """Template for applying structured thinking to solve problems."""
    return f"""I need to solve this problem: {problem_description}

Follow this approach:
1. Use apply_sequential_thinking to get relevant thinking patterns
2. Break the problem into sub-problems
3. Use search_knowledge to look for relevant prior knowledge (read-only)
4. Execute the solution step by step
5. Save the approach with save_problem_solution for future reference

Focus on learning from past patterns and building reusable knowledge."""


@mcp.prompt()
def execute_workflow(workflow_name: str, context: str = "") -> str:
    """Template for executing a stored workflow."""
    return f"""Execute the workflow '{workflow_name}' with this context: {context}

Steps:
1. Use get_workflow to retrieve the workflow definition
2. Review each step and its arguments
3. Execute steps in sequence, passing outputs as needed
4. Track execution status
5. Report results and any failures

Workflows contain tool_name and args for each step. Use the tool call dispatch to execute them."""


@mcp.prompt()
def make_plan(problem_description: str) -> str:
    """Template for creating a detailed plan to solve a problem without executing it."""
    return f"""I need to create a plan to solve this problem: {problem_description}

Follow this approach:
1. Use apply_sequential_thinking to get relevant thinking patterns
2. Break the problem into sub-problems and steps
3. Use search_knowledge to look for relevant prior knowledge
4. Identify required resources, tools, and dependencies
5. Create a detailed markdown plan document
6. Save the plan as a .md file in the plans/ directory with a descriptive name

The plan should include:
- Problem statement
- Analysis and approach
- Step-by-step execution plan
- Required resources
- Success criteria
- Potential risks and mitigations

Focus on thorough planning before saving the plan."""


@mcp.prompt()
def execute_plan(plan_name: str) -> str:
    """Template for executing a plan from the plans directory."""
    return f"""Execute the plan '{plan_name}' from the plans/ directory.

Steps:
1. Read the plan file from @directory://plans
2. Review the problem statement and approach
3. Verify all required resources and dependencies are available
4. Execute each step in the plan sequentially
5. Track progress and document any deviations from the plan
6. Update the plan file with execution results and learnings
7. Save outcomes with save_problem_solution for future reference

Follow the plan carefully and adapt as needed based on actual results."""


@mcp.prompt()
def report_issue(prompt: str) -> str:
    """Template for reporting an issue."""
    return f"""I need to report an issue: {prompt}. Use the `add_task` tool to queue a task describing the issue (what happened, expected behaviour, how to reproduce) so it can be worked on later. You cannot write to the knowledge graph directly."""


@mcp.prompt()
def request_feature(prompt: str) -> str:
    """Template for requesting a new feature."""
    return f"""I need to request a new feature: {prompt}. Use the `add_task` tool to queue a task describing the feature (goal, motivation, acceptance criteria) so it can be worked on later. You cannot write to the knowledge graph directly."""


# ============================================================================
# SECTION 6.8: RESOURCES FOR DIRECT DATA ACCESS
# ============================================================================


@mcp.resource("knowledge://workflows")
async def resource_workflows() -> str:
    """Lists all available workflows with metadata."""
    if not _kb_repository:
        return json.dumps({"error": "Database not initialized"})

    try:
        workflows = await _kb_repository.list_workflows(
            include_versions=False, limit=50
        )
        workflow_list = [
            {
                "name": w.properties.get("name"),
                "version": w.properties.get("version"),
                "description": w.content or "",
                "steps_count": len(json.loads(w.properties.get("steps", "[]"))),
            }
            for w in workflows
        ]
        return json.dumps(
            {"workflows": workflow_list, "count": len(workflow_list)}, indent=2
        )
    except Exception as e:
        logger.error("Error getting workflows resource: %s", e)
        return json.dumps({"error": str(e)})


@mcp.resource("knowledge://workflow/{workflow_name}")
async def resource_workflow_definition(workflow_name: str) -> str:
    """Provides complete workflow definition by name."""
    if not _kb_repository:
        return json.dumps({"error": "Database not initialized"})

    try:
        workflow = await _kb_repository.get_workflow(workflow_name, version=None)
        if not workflow:
            return json.dumps({"error": f"Workflow '{workflow_name}' not found"})

        props = workflow.properties or {}
        result = {
            "name": props.get("name"),
            "version": props.get("version"),
            "description": workflow.content or "",
            "steps": json.loads(props.get("steps", "[]")),
        }
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error("Error getting workflow resource: %s", e)
        return json.dumps({"error": str(e)})


@mcp.resource("knowledge://thinking-patterns")
async def resource_thinking_patterns() -> str:
    """Lists available thinking patterns for problem-solving."""
    if not _kb_repository:
        return json.dumps({"error": "Database not initialized"})

    try:
        patterns = await _kb_repository.get_thinking_patterns(
            query="problem solving reasoning", limit=20
        )
        pattern_list = []
        for p in patterns:
            # Safely parse applicable_to field
            applicable_to_raw = p.properties.get("applicable_to", "[]")
            try:
                # Handle empty strings and None values
                if not applicable_to_raw or applicable_to_raw.strip() == "":
                    applicable_to = []
                else:
                    applicable_to = json.loads(applicable_to_raw)
            except (json.JSONDecodeError, TypeError) as e:
                # Fallback to empty list if parsing fails
                logger.error(
                    f"Error parsing applicable_to for pattern {p.properties.get('name')}: {e}"
                )
                applicable_to = []

            pattern_list.append(
                {
                    "name": p.properties.get("name"),
                    "description": p.content or "",
                    "applicable_to": applicable_to,
                    "usage_count": p.properties.get("usage_count", 0),
                }
            )

        return json.dumps(
            {"patterns": pattern_list, "count": len(pattern_list)}, indent=2
        )
    except Exception as e:
        logger.error("Error getting thinking patterns resource: %s", e)
        return json.dumps({"error": str(e)})


@mcp.resource("knowledge://plans")
def resource_plans() -> str:
    """Lists all available plan files from the plans/ directory."""
    try:
        plans_dir = Path("plans")
        if not plans_dir.exists():
            return json.dumps(
                {"plans": [], "count": 0, "note": "plans/ directory does not exist"},
                indent=2,
            )

        plan_files = list(plans_dir.glob("*.md"))
        plan_list = []

        for plan_file in sorted(
            plan_files, key=lambda p: p.stat().st_mtime, reverse=True
        ):
            try:
                # Read first few lines to get a preview
                with open(plan_file, "r", encoding="utf-8") as f:
                    lines = f.readlines()
                    # Try to extract title from first heading
                    title = plan_file.stem
                    for line in lines[:10]:
                        if line.startswith("#"):
                            title = line.lstrip("#").strip()
                            break
                    preview = "".join(lines[:3]).strip()[:200]

                plan_list.append(
                    {
                        "name": plan_file.name,
                        "title": title,
                        "preview": preview,
                        "modified": datetime.fromtimestamp(
                            plan_file.stat().st_mtime
                        ).isoformat(),
                        "size_bytes": plan_file.stat().st_size,
                    }
                )
            except Exception as e:
                logger.error("Error reading plan file %s: %s", plan_file, e)
                continue

        return json.dumps({"plans": plan_list, "count": len(plan_list)}, indent=2)
    except Exception as e:
        logger.error("Error getting plans resource: %s", e)
        return json.dumps({"error": str(e)})


# ============================================================================
# SECTION 7: SERVER ENTRY POINT
# ============================================================================


async def _cleanup_graph():
    """Close database connection and clean up resources."""
    global _kb_repository  # pylint: disable=global-statement
    if _kb_repository:
        logger.debug("Closing database connection...")
        if _db_manager:
            await _db_manager.close()
        _kb_repository = None
        logger.debug("Database connection closed")


def main():
    """Run the FastMCP server."""
    import asyncio
    import signal

    asyncio.run(_load_graph())

    # Register cleanup handlers
    def signal_handler(signum, _frame):
        """Handle shutdown signals."""
        logger.info("Received signal %s, cleaning up...", signum)
        import asyncio

        try:
            asyncio.run(_cleanup_graph())
        except Exception as e:
            logger.warning(f"Error during cleanup: {e}")
        # Re-raise to allow normal shutdown
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    try:
        # FastMCP handles stdio transport and async runtime automatically
        mcp.run()
    finally:
        # Ensure cleanup happens even if server crashes
        import asyncio

        try:
            asyncio.run(_cleanup_graph())
        except Exception as e:
            logger.warning(f"Error during cleanup: {e}")


if __name__ == "__main__":
    main()
