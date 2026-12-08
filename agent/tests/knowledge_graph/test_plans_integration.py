"""Plans on real pgvector: save_plan, draft/approve/abandon, ownership over the API, search
visibility, the plan commands, running a plan in a chat and the todo -> plan sync."""

from __future__ import annotations

import asyncio
import os
import re
from types import SimpleNamespace

import pytest
from conftest import unit

from knowledge_graph import plans as P

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"),
]

ALICE, BOB = "alice", "bob"
ARGS = {
    "title": "Move the blog",
    "goal": "The blog is served as a static site.",
    "steps": ["Create the repo", "Write the config", "Deploy"],
    "approach": "Use a static site generator.",
    "risks": "- DNS downtime",
    "success_criteria": "The site is live.",
}


@pytest.fixture(autouse=True)
def _store_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_DOCUMENT_STORE_DIR", str(tmp_path / "docs"))


class As:
    def __init__(self, user, thread="chat-1"):
        self.user, self.thread = user, thread

    def __enter__(self):
        from knowledge_graph.recall import CURRENT_THREAD_ID, CURRENT_USER_ID

        self.t = (CURRENT_USER_ID.set(self.user), CURRENT_THREAD_ID.set(self.thread))

    def __exit__(self, *a):
        from knowledge_graph.recall import CURRENT_THREAD_ID, CURRENT_USER_ID

        CURRENT_USER_ID.reset(self.t[0])
        CURRENT_THREAD_ID.reset(self.t[1])


@pytest.fixture
def tools(store, monkeypatch):
    from knowledge_graph.recall import build_memory_tools

    async def chat_delegate(self, thread_id):  # the real one reads a chat node
        return thread_id in {"delegate-chat"}

    monkeypatch.setattr(type(store), "chat_delegate", chat_delegate)
    return {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(0))}


@pytest.fixture
def client(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from middleware.auth_middleware import get_current_active_user
    from servers.chat.routes import documents as docs_route
    from servers.chat.routes import plans as plans_route

    for route in (docs_route, plans_route):
        monkeypatch.setattr(route, "_store", lambda: store)
    monkeypatch.setattr(docs_route, "_embed_batch", lambda texts: [unit(0) for _ in texts])
    app = FastAPI()
    app.include_router(docs_route.router)
    app.include_router(plans_route.router)
    who = {"id": ALICE}
    app.dependency_overrides[get_current_active_user] = lambda: SimpleNamespace(id=who["id"])
    c = TestClient(app)
    c.who = who
    return c


async def call(client, method, url, **kw):
    return await asyncio.to_thread(lambda: getattr(client, method)(url, **kw))


async def make(tools, thread="chat-1", **over):
    with As(ALICE, thread):
        out = await tools["save_plan"].ainvoke({**ARGS, **over})
    m = re.search(r"plan_id: (\S+)", out)
    return out, (m.group(1) if m else None)


# -- save_plan ----------------------------------------------------------------------------------


async def test_save_plan_stores_a_draft_in_the_plans_collection(store, tools):
    out, pid = await make(tools)
    assert out.startswith("Saved the plan as a draft in the collection 'Plans'")
    assert "plan_name: move-the-blog.md" in out and "steps: 3" in out and "DRAFT" in out
    assert [(c["name"], c["documents"]) for c in await store.list_collections(ALICE)] == [("Plans", 1)]

    [row] = await store.list_documents(ALICE)
    assert (row["kind"], row["plan_status"], row["source"], row["reviewed"], row["chat_id"]) == (
        "plan", "draft", "generated", False, "chat-1")
    plan = await P.get_plan(store, ALICE, pid)
    assert plan["status"] == "draft" and plan["title"] == "Move the blog" and plan["goal"] == ARGS["goal"]
    assert [(s["id"], s["text"], s["status"]) for s in plan["steps"]] == [
        ("s1", "Create the repo", "pending"), ("s2", "Write the config", "pending"), ("s3", "Deploy", "pending")]
    md = await P.plan_markdown(store, ALICE, pid)
    assert "## Steps" in md and "1. Create the repo" in md and "## Risks" in md
    # the same plan again changes nothing
    again, pid2 = await make(tools)
    assert again.startswith("This exact plan is already saved") and pid2 == pid
    assert len(await store.list_documents(ALICE)) == 1


async def test_save_plan_validation_collections_delegates_and_no_user(store, tools):
    await store.create_collection(ALICE, "Work")
    out, pid = await make(tools, collection="work")
    assert "collection 'Work'" in out and pid
    assert [c["name"] for c in await store.list_collections(ALICE)] == ["Work"]  # no Plans made
    bad, _ = await make(tools, title="Other", collection="Nope")
    assert bad.startswith("Error:") and "Work" in bad
    for over in ({"steps": []}, {"title": ""}, {"goal": ""}, {"steps": ["y" * 301]}):
        refused, _ = await make(tools, **over)
        assert refused.startswith("Error:") and "Nothing was saved" in refused
    delegate, _ = await make(tools, thread="delegate-chat", title="By a delegate")
    assert delegate.startswith("Error:") and "delegate" in delegate
    with As(None):
        assert (await tools["save_plan"].ainvoke(ARGS)).startswith("Error:")
    assert len(await store.list_documents(ALICE)) == 1 and await store.list_documents(BOB) == []


# -- draft -> approved; search and ownership ----------------------------------------------------


async def test_drafts_are_not_searched_until_approved_and_abandoned_plans_are_labelled(store, tools, client):
    _, pid = await make(tools)

    async def found():
        with As(ALICE):
            return await tools["search_documents"].ainvoke({"query": "static site"})

    assert "move-the-blog" not in await found()
    with As(ALICE):
        inc = await tools["search_documents"].ainvoke({"query": "static site", "include_generated": True})
    assert "plan, draft" in inc and "unreviewed" in inc

    ok = await call(client, "post", f"/api/plans/{pid}/approve")
    assert ok.status_code == 200 and ok.json()["status"] == "approved" and ok.json()["reviewed"] is True
    assert "plan, approved" in await found()
    assert (await call(client, "post", f"/api/plans/{pid}/approve")).json()["status"] == "approved"  # idempotent

    gone = await call(client, "post", f"/api/plans/{pid}/abandon")
    assert gone.json()["status"] == "abandoned" and gone.json()["reviewed"] is True
    assert "plan, abandoned" in await found()
    assert (await call(client, "post", f"/api/plans/{pid}/approve")).status_code == 409
    assert (await call(client, "post", f"/api/plans/{pid}/abandon")).json()["status"] == "abandoned"


async def test_plan_api_lists_details_and_is_owner_only(store, tools, client):
    _, pid = await make(tools)
    assert (await call(client, "get", "/api/documents")).json()[0]["kind"] == "plan"
    assert (await call(client, "get", "/api/documents", params={"kind": "plan"})).json()[0]["plan_status"] == "draft"
    assert (await call(client, "get", "/api/documents", params={"kind": "x"})).status_code == 422
    items = (await call(client, "get", "/api/plans")).json()
    assert [i["id"] for i in items] == [pid] and items[0]["step_counts"]["pending"] == 3
    detail = (await call(client, "get", f"/api/plans/{pid}")).json()
    assert detail["steps"][0]["text"] == "Create the repo" and "## Goal" in detail["text"] and detail["chats"] == []

    client.who["id"] = BOB
    assert (await call(client, "get", "/api/plans")).json() == []
    for method, url in (("get", f"/api/plans/{pid}"), ("post", f"/api/plans/{pid}/approve"),
                        ("post", f"/api/plans/{pid}/abandon")):
        assert (await call(client, method, url)).status_code == 404
    assert (await call(client, "get", "/api/plans/not-a-uuid")).status_code == 404
    assert (await call(client, "get", "/api/plans/00000000-0000-0000-0000-000000000000")).status_code == 404
    # the generic document routes do not hand out or discard another user's plan either
    assert (await call(client, "delete", f"/api/documents/{pid}")).status_code == 404
    client.who["id"] = ALICE
    assert (await call(client, "get", f"/api/plans/{pid}")).json()["status"] == "draft"  # untouched

    # an ordinary generated document is not a plan; a plan cannot be reviewed around approval
    with As(ALICE):
        note = await tools["save_document"].ainvoke({"title": "Notes", "content": "plain notes"})
    assert note.startswith("Saved")
    other = next(d for d in await store.list_documents(ALICE) if d["kind"] is None)
    assert (await call(client, "get", f"/api/plans/{other['id']}")).status_code == 404
    assert (await call(client, "post", f"/api/documents/{pid}/review", json={"reviewed": True})).status_code == 422
    assert (await call(client, "get", "/api/plans", params={"chat_id": "chat-1"})).json() == []


async def test_discarding_a_draft_deletes_it_and_a_draft_dies_with_its_chat(store, tools, client):
    _, pid = await make(tools)
    assert (await call(client, "delete", f"/api/documents/{pid}")).status_code == 200
    assert await store.list_documents(ALICE) == []
    _, kept = await make(tools, thread="chat-2", title="Approved one")
    _, drafted = await make(tools, thread="chat-2", title="Draft one")
    await P.approve_plan(store, ALICE, kept)
    removed = await store.delete_generated_documents_for_chat("chat-2")
    assert len(removed) == 1
    assert [d["id"] for d in await store.list_documents(ALICE)] == [__import__("uuid").UUID(kept)]
    assert drafted


# -- running ------------------------------------------------------------------------------------


async def approved(store, tools, **over):
    _, pid = await make(tools, **over)
    await P.approve_plan(store, ALICE, pid)
    return pid


async def test_start_requires_approval_and_one_active_chat_per_plan(store, tools):
    _, pid = await make(tools)
    with pytest.raises(P.PlanError, match="draft"):
        await P.start_plan(store, ALICE, pid, "chat-a")
    await P.approve_plan(store, ALICE, pid)
    started = await P.start_plan(store, ALICE, pid, "chat-a:task:7")
    assert started["status"] == "in_progress" and started["active_chat_id"] == "chat-a"
    assert await store.find_plan_for_chat(ALICE, "chat-a") == __import__("uuid").UUID(pid)
    assert await store.find_plan_for_chat(BOB, "chat-a") is None

    moved = await P.start_plan(store, ALICE, pid, "chat-b")
    assert moved["active_chat_id"] == "chat-b"
    chats = (await P.get_plan(store, ALICE, pid))["chats"]
    assert [(c["chat_id"], bool(c["ended_at"])) for c in chats] == [("chat-a", True), ("chat-b", False)]
    assert chats[0]["note"] == "moved to another chat"
    assert await store.find_plan_for_chat(ALICE, "chat-a") is None
    again = await P.start_plan(store, ALICE, pid, "chat-b")  # same chat again: no new entry
    assert len((await P.get_plan(store, ALICE, pid))["chats"]) == 2 and again["active_chat_id"] == "chat-b"

    other = await approved(store, tools, title="Second plan")
    await P.start_plan(store, ALICE, other, "chat-b")  # a chat runs one plan at a time
    assert (await P.get_plan(store, ALICE, pid))["active_chat_id"] is None
    assert (await P.get_plan(store, ALICE, other))["active_chat_id"] == "chat-b"

    await P.abandon_plan(store, ALICE, other)
    with pytest.raises(P.PlanError, match="abandoned"):
        await P.start_plan(store, ALICE, other, "chat-c")
    with pytest.raises(P.PlanNotFound):
        await P.start_plan(store, BOB, pid, "chat-z")


def sync_request(todos, name="write_todos"):
    return SimpleNamespace(tool_call={"name": name, "args": {"todos": todos}, "id": "1"})


@pytest.fixture
def sync(store, monkeypatch):
    from knowledge_graph import recall
    from sparky.plan_sync import PlanSyncMiddleware

    monkeypatch.setattr(recall, "_default_store", lambda: store)
    mw = PlanSyncMiddleware()

    async def run(user, thread, todos, name="write_todos"):
        async def handler(req):
            return "tool result"

        with As(user, thread):
            return await mw.awrap_tool_call(sync_request(todos, name), handler)

    return run


async def test_write_todos_calls_sync_to_the_plan_and_finish_it(store, tools, sync):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "chat-a")

    assert await sync(ALICE, "chat-a", [
        {"content": "Create the repo", "status": "in_progress"},
        {"content": "Write the config", "status": "pending"},
        {"content": "Buy milk", "status": "pending"},
    ]) == "tool result"
    plan = await P.get_plan(store, ALICE, pid)
    assert [s["status"] for s in plan["steps"]] == ["in_progress", "pending", "pending"] and plan["status"] == "in_progress"
    assert plan["steps"][0]["updated_at"]

    # the model drops step 3 and ticks the first two; the dropped step is left as it was
    await sync(ALICE, "chat-a", [
        {"content": "Create the repo", "status": "completed"},
        {"content": "Write the config", "status": "in_progress"},
    ])
    plan = await P.get_plan(store, ALICE, pid)
    assert [s["status"] for s in plan["steps"]] == ["completed", "in_progress", "pending"]
    assert plan["step_counts"]["completed"] == 1

    await sync(ALICE, "chat-a", [{"content": "Write the config", "status": "completed"}, {"content": "Deploy", "status": "completed"}])
    plan = await P.get_plan(store, ALICE, pid)
    assert plan["status"] == "done" and plan["active_chat_id"] is None
    assert plan["chats"][0]["ended_at"]
    assert await store.find_plan_for_chat(ALICE, "chat-a") is None
    with pytest.raises(P.PlanError):
        await P.start_plan(store, ALICE, pid, "chat-a")


async def test_sync_ignores_other_chats_other_users_other_tools_and_failures(store, tools, sync):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "chat-a")
    done = [{"content": s, "status": "completed"} for s in ARGS["steps"]]
    await sync(ALICE, "chat-other", done)       # a chat without an active plan
    await sync(BOB, "chat-a", done)             # someone else's chat id
    await sync(ALICE, "chat-a", done, name="read_file")  # not write_todos
    await sync(ALICE, "chat-a", "garbage")      # a malformed call is not an error
    plan = await P.get_plan(store, ALICE, pid)
    assert plan["status"] == "in_progress" and all(s["status"] == "pending" for s in plan["steps"])


async def test_an_abandoned_plan_is_no_longer_written_to(store, tools, sync):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "chat-a")
    await P.abandon_plan(store, ALICE, pid)
    await sync(ALICE, "chat-a", [{"content": "Deploy", "status": "completed"}])
    assert all(s["status"] == "pending" for s in (await P.get_plan(store, ALICE, pid))["steps"])


# -- the commands -------------------------------------------------------------------------------


def fake_bot(store, user=ALICE, chat="chat-a"):
    return SimpleNamespace(
        file_service=SimpleNamespace(repository=SimpleNamespace(db_manager=store.db_manager)),
        _context_user_id=lambda: user, _chat_id=chat, _thread_id=chat, langchain_toolchain=None,
    )


async def run_command(bot, text):
    from sparky.middleware.base import MessageContext
    from sparky.middleware.message_middlewares import CommandPromptMiddleware

    async def nxt(ctx):
        return ctx

    return await CommandPromptMiddleware()(MessageContext(message=text, bot_instance=bot), nxt)


async def test_make_plan_command_rewrites_the_message(store):
    ctx = await run_command(fake_bot(store), "/make_plan move the blog to a static site")
    assert "Problem: move the blog to a static site" in ctx.modified_message and "`save_plan`" in ctx.modified_message
    empty = await run_command(fake_bot(store), "/make_plan")
    assert "Usage: /make-plan" in empty.modified_message


async def test_dashed_and_underscore_plan_commands_behave_the_same(store, tools):
    for a, b in (("/make_plan move the blog", "/make-plan move the blog"), ("/make_plan", "/make-plan")):
        one, two = await run_command(fake_bot(store), a), await run_command(fake_bot(store), b)
        assert one.modified_message == two.modified_message
        assert one.modified_message.replace("/make_plan", "/make-plan") == two.modified_message
    pid = await approved(store, tools)
    old = (await run_command(fake_bot(store, chat="c-old"), "/execute_plan MOVE-THE-BLOG.md")).modified_message
    new = (await run_command(fake_bot(store, chat="c-new"), "/execute-plan MOVE-THE-BLOG.md")).modified_message
    assert old == new and "Carry out the approved plan" in new and pid
    assert (await run_command(fake_bot(store), "/execute_plan")).modified_message == (
        await run_command(fake_bot(store), "/execute-plan")
    ).modified_message


async def test_execute_plan_command_starts_the_plan_and_loads_its_steps(store, tools):
    pid = await approved(store, tools)
    ctx = await run_command(fake_bot(store), "/execute_plan MOVE-THE-BLOG.md")
    msg = ctx.modified_message
    assert 'Carry out the approved plan "Move the blog"' in msg and "write_todos" in msg
    assert '- content: "Create the repo", status: in_progress' in msg and "## Goal" in msg
    plan = await P.get_plan(store, ALICE, pid)
    assert plan["status"] == "in_progress" and plan["active_chat_id"] == "chat-a"
    assert (await store.find_plan_for_chat(ALICE, "chat-a")) is not None
    # without .md, by title, with a fragment: still found
    for typed in ("move-the-blog", "Move the blog", "blog"):
        assert "Carry out the approved plan" in (await run_command(fake_bot(store), f"/execute_plan {typed}")).modified_message


async def test_execute_plan_command_problems_are_a_message_not_a_run(store, tools):
    _, draft = await make(tools)
    bot = fake_bot(store)
    msg = (await run_command(bot, "/execute_plan move-the-blog")).modified_message
    assert "still a draft" in msg and "Approve it first" in msg and "do nothing else" in msg
    assert "no plan named" in (await run_command(bot, "/execute_plan nothing")).modified_message
    usage = (await run_command(bot, "/execute_plan")).modified_message
    assert "Usage: /execute-plan" in usage and "no approved plans" in usage
    assert "Plans belong" in (await run_command(fake_bot(store, user=None), "/execute_plan x")).modified_message
    assert "no plan named" in (await run_command(fake_bot(store, user=BOB), "/execute_plan move-the-blog")).modified_message
    assert "delegate" in (await run_command(fake_bot(store, chat="delegate-chat"), "/execute_plan x")).modified_message
    assert (await P.get_plan(store, ALICE, draft))["status"] == "draft"
    await P.approve_plan(store, ALICE, draft)
    await P.abandon_plan(store, ALICE, draft)
    assert "abandoned" in (await run_command(bot, "/execute_plan move-the-blog")).modified_message
    await store.delete_document(ALICE, __import__("uuid").UUID(draft))


async def test_execute_plan_prefers_the_most_recent_runnable_match(store, tools):
    old = await approved(store, tools, title="Move blog", steps=["Old step"])
    new = await approved(store, tools, title="Move blog again", steps=["New step"])
    assert (await store.get_document(ALICE, __import__("uuid").UUID(new)))["id"]
    msg = (await run_command(fake_bot(store), "/execute_plan blog")).modified_message
    assert "New step" in msg and "Old step" not in msg
    exact = (await run_command(fake_bot(store, chat="chat-z"), "/execute_plan Move blog")).modified_message
    assert "Old step" in exact and old


# -- the run log --------------------------------------------------------------------------------


async def noted(tools, user, thread, **args):
    with As(user, thread):
        return await tools["note_plan_step"].ainvoke(args)


async def test_note_plan_step_records_notes_in_the_log_and_the_api_and_get_document_show_them(store, tools, client):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "chat-a")
    assert "No plan is running" in await noted(tools, ALICE, "chat-x", step="s1", note="x")
    assert "No plan is running" in await noted(tools, BOB, "chat-a", step="s1", note="x")
    assert (await noted(tools, ALICE, "chat-a", step="s1", note="Repo is blog-static", status="completed")).startswith("Noted")
    assert (await noted(tools, ALICE, "chat-a", step="write the config", note="Config in site.toml")).startswith("Noted on step s2")

    plan = await P.get_plan(store, ALICE, pid)
    assert [s["status"] for s in plan["steps"]] == ["completed", "pending", "pending"]
    assert [s["note"] for s in plan["steps"]] == ["Repo is blog-static", "Config in site.toml", ""]

    detail = (await call(client, "get", f"/api/plans/{pid}")).json()
    assert [(e["step_id"], e["step"], e["note"], e["status"], e["chat_id"]) for e in detail["log"]] == [
        ("s2", "Write the config", "Config in site.toml", "", "chat-a"),
        ("s1", "Create the repo", "Repo is blog-static", "completed", "chat-a"),
    ]  # newest first
    assert detail["log"][0]["at"] and detail["steps"][0]["note"] == "Repo is blog-static"

    with As(ALICE, "chat-a"):
        out = await tools["get_document"].ainvoke({"document": "Move the blog"})
    assert "1. [completed] Create the repo (s1)" in out and "note: Repo is blog-static" in out
    assert "run log (newest first" in out and "s2: Config in site.toml" in out and "s1 [completed]: Repo is blog-static" in out

    client.who["id"] = BOB
    assert (await call(client, "get", f"/api/plans/{pid}")).status_code == 404


async def test_finishing_by_note_closes_the_plan_and_the_chat_still_finds_it_for_a_while(store, tools):
    pid = await approved(store, tools, steps=["One", "Two"])
    await P.start_plan(store, ALICE, pid, "chat-a")
    await noted(tools, ALICE, "chat-a", step="s1", note="a", status="completed")
    out = await noted(tools, ALICE, "chat-a", step="s2", note="b", status="completed")
    assert "the plan is done" in out
    plan = await P.get_plan(store, ALICE, pid)
    assert plan["status"] == "done" and plan["active_chat_id"] is None and plan["chats"][0]["ended_at"]
    uid = __import__("uuid").UUID(pid)
    assert await store.find_plan_for_chat(ALICE, "chat-a") is None
    assert await store.find_finished_plan_for_chat(ALICE, "chat-a", 600) == uid
    assert await store.find_finished_plan_for_chat(ALICE, "chat-a:task:2", 600) == uid
    assert await store.find_finished_plan_for_chat(ALICE, "chat-b", 600) is None
    assert await store.find_finished_plan_for_chat(BOB, "chat-a", 600) is None
    assert await store.find_finished_plan_for_chat(ALICE, "chat-a", 0) is None  # too long ago
    assert "No plan is running" in await noted(tools, ALICE, "chat-a", step="s1", note="late")


async def test_the_log_survives_an_edit_of_the_plan(store, tools):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "chat-a")
    await noted(tools, ALICE, "chat-a", step="s1", note="kept note", status="completed")
    result = await P.edit_plan(
        store, ALICE, pid, {"steps": ["Create the repo", "Write the config", "Deploy", "Announce"]},
        author="user", embed_batch=lambda texts: [unit(0) for _ in texts],
    )
    assert result["changed"]
    detail = await P.plan_detail(store, ALICE, result["plan"]["id"])
    assert detail["id"] != pid and [e["note"] for e in detail["log"]] == ["kept note"]
    assert detail["steps"][0]["note"] == "kept note" and detail["steps"][0]["status"] == "completed"
    assert "No plan is running" not in await noted(tools, ALICE, "chat-a", step="s4", note="on the new version")


async def test_a_delegate_chat_cannot_note_a_plan(store, tools):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "delegate-chat")  # not possible through the command, but the tool must refuse too
    out = await noted(tools, ALICE, "delegate-chat", step="s1", note="x")
    assert "delegate" in out
    assert (await P.plan_detail(store, ALICE, pid))["log"] == []
