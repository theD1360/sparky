"""Plan versions and scheduled runs on real pgvector: an edit is a new document, only the latest
version is listed and searched, step state carries over by id, Sparky's edit of an approved plan is a
draft proposal, approving it replaces the runnable version (a run goes on), the PUT / versions API is
owner-only, and unattended (scheduled) runs only take approved plans."""

from __future__ import annotations

import asyncio
import os
import re
import uuid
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
EMBED = lambda texts: [unit(0) for _ in texts]  # noqa: E731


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

    async def chat_delegate(self, thread_id):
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
        monkeypatch.setattr(route, "_embed_batch", EMBED)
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
    return re.search(r"plan_id: (\S+)", out).group(1)


async def approved(store, tools, **over):
    pid = await make(tools, **over)
    await P.approve_plan(store, ALICE, pid)
    return pid


async def user_edit(store, pid, **changes):
    return await P.edit_plan(store, ALICE, pid, changes, author="user", embed_batch=EMBED)


async def sparky_edit(store, pid, thread="chat-9", **changes):
    return await P.edit_plan(store, ALICE, pid, changes, author="sparky", embed_batch=EMBED, thread_id=thread)


def ids(plan):
    return [(s["id"], s["text"], s["status"]) for s in plan["steps"]]


# -- versions are new documents; only the latest is the plan ------------------------------------------


async def test_a_user_edit_is_a_new_document_and_only_the_latest_is_listed_and_searched(store, tools):
    pid = await approved(store, tools)
    out = await user_edit(store, pid, steps=["Create the repo", "Write the config", "Ship it to prod"], goal="Serve it statically.")
    v2 = out["plan"]
    assert out["changed"] and not out["proposal"] and v2["id"] != pid
    assert v2["plan_id"] == pid and v2["previous_version_id"] == pid and v2["author"] == "user"
    assert v2["status"] == "approved" and v2["reviewed"] is True and v2["goal"] == "Serve it statically."

    # a different document with its own text, passages and embeddings
    assert "Ship it to prod" in await P.plan_markdown(store, ALICE, v2["id"])
    assert "Deploy" in await P.plan_markdown(store, ALICE, pid)
    assert [r["id"] for r in await store.list_documents(ALICE)] == [uuid.UUID(v2["id"])]
    assert [p["id"] for p in await P.list_plans(store, ALICE)] == [v2["id"]]
    with As(ALICE):
        found = await tools["search_documents"].ainvoke({"query": "static site"})
    assert "Ship it to prod" in found and "Deploy" not in found
    # the old version stays readable, labelled as not the latest
    old = await P.plan_detail(store, ALICE, pid)
    assert old["is_latest"] is False and old["latest_id"] == v2["id"] and old["version"] == 1 and old["version_count"] == 2
    new = await P.plan_detail(store, ALICE, v2["id"])
    assert new["is_latest"] and new["version"] == 2 and new["proposal"] is None
    versions = await P.list_versions(store, ALICE, pid)  # a version id resolves to the plan
    assert [(v["id"], v["version"], v["author"], v["is_latest"]) for v in versions] == [
        (v2["id"], 2, "user", True), (pid, 1, "sparky", False)]
    assert versions[0]["step_count"] == 3 and versions[0]["status"] == "approved"
    # a name or an old version id both find the current version to run
    assert (await P.find_plan_by_name(store, ALICE, pid))[0]["id"] == v2["id"]
    assert (await P.find_plan_by_name(store, ALICE, "move-the-blog"))[0]["id"] == v2["id"]


async def test_no_change_makes_no_version_and_bad_edits_are_refused(store, tools):
    pid = await approved(store, tools)
    same = await user_edit(store, pid, steps=ARGS["steps"])
    assert same["changed"] is False and same["plan"]["id"] == pid
    for bad in ({"steps": []}, {"title": "x" * 200}, {"steps": ["y" * 301]}, {"goal": "g" * 2001}):
        with pytest.raises(P.PlanInvalid):
            await user_edit(store, pid, **bad)
    assert len(await P.list_versions(store, ALICE, pid)) == 1
    with pytest.raises(P.PlanNotFound):
        await P.edit_plan(store, BOB, pid, {"goal": "mine now"}, author="user", embed_batch=EMBED)
    await P.abandon_plan(store, ALICE, pid)
    with pytest.raises(P.PlanError, match="abandoned"):
        await user_edit(store, pid, goal="too late")


async def test_reverting_to_an_old_text_still_makes_a_new_version(store, tools):
    pid = await approved(store, tools)
    v2 = (await user_edit(store, pid, goal="Another goal."))["plan"]
    v3 = (await user_edit(store, v2["id"], goal=ARGS["goal"]))["plan"]  # exactly version 1's text again
    assert v3["id"] not in (pid, v2["id"]) and v3["goal"] == ARGS["goal"]
    assert [v["version"] for v in await P.list_versions(store, ALICE, pid)] == [3, 2, 1]
    assert [r["id"] for r in await store.list_documents(ALICE)] == [uuid.UUID(v3["id"])]


async def test_only_the_latest_version_can_be_edited_by_the_user(store, tools):
    pid = await approved(store, tools)
    await user_edit(store, pid, goal="Two.")
    with pytest.raises(P.PlanError, match="not the latest"):
        await user_edit(store, pid, goal="Three.")  # the id of version 1


async def test_deleting_a_plan_deletes_every_version(store, tools, client):
    pid = await approved(store, tools)
    v2 = (await user_edit(store, pid, goal="Two."))["plan"]
    assert (await call(client, "delete", f"/api/documents/{v2['id']}")).status_code == 200
    for version in (pid, v2["id"]):
        assert await store.get_document(ALICE, uuid.UUID(version)) is None
    assert await store.list_doc_chunks(ALICE, uuid.UUID(pid)) == []


# -- step state carries over by id ------------------------------------------------------------------


async def test_step_state_carries_over_by_id_reworded_steps_keep_their_id_new_ones_start_pending(store, tools):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "chat-a")
    await P.sync_todos(store, ALICE, "chat-a", [
        {"content": "Create the repo", "status": "completed"}, {"content": "Write the config", "status": "in_progress"}])

    out = await user_edit(store, pid, steps=[
        "Create the git repository",       # reworded at the same position: keeps s1 and its state
        "Write the config",                # unchanged: s2 stays in progress
        "Add a CI check",                  # new: s4, pending
        "Deploy",                          # unchanged: s3
    ])
    plan = out["plan"]
    assert ids(plan) == [("s1", "Create the git repository", "completed"), ("s2", "Write the config", "in_progress"),
                         ("s4", "Add a CI check", "pending"), ("s3", "Deploy", "pending")]
    assert plan["status"] == "in_progress" and plan["active_chat_id"] == "chat-a"
    assert [(c["chat_id"], bool(c["ended_at"])) for c in plan["chats"]] == [("chat-a", False)]
    assert await store.find_plan_for_chat(ALICE, "chat-a") == uuid.UUID(plan["id"])  # the run moved to the new version
    assert (await P.get_plan(store, ALICE, pid))["active_chat_id"] is None

    # a step removed is dropped and its id is never handed out again
    again = (await user_edit(store, plan["id"], steps=["Create the git repository", "Write the config", "Deploy", "Celebrate"]))["plan"]
    assert [s["id"] for s in again["steps"]] == ["s1", "s2", "s3", "s5"]
    # explicit ids from the editor win over text and position (a reorder keeps state)
    items = [{"id": s["id"], "text": s["text"]} for s in reversed(again["steps"])]
    flipped = (await user_edit(store, again["id"], steps=items))["plan"]
    assert ids(flipped) == [("s5", "Celebrate", "pending"), ("s3", "Deploy", "pending"),
                            ("s2", "Write the config", "in_progress"), ("s1", "Create the git repository", "completed")]


async def test_a_run_that_started_before_a_reword_still_reports_by_the_old_wording(store, tools):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "chat-a")
    plan = (await user_edit(store, pid, steps=["Create the git repository", "Write the config", "Deploy"]))["plan"]
    await P.sync_todos(store, ALICE, "chat-a", [{"content": "Create the repo", "status": "completed"}])  # the chat's old list
    assert (await P.get_plan(store, ALICE, plan["id"]))["steps"][0]["status"] == "completed"


async def test_status_after_an_edit(store, tools):
    # removing the only unfinished step finishes the plan; adding a step to a done plan reopens it
    pid = await approved(store, tools, steps=["One", "Two"])
    await P.start_plan(store, ALICE, pid, "chat-a")
    await P.sync_todos(store, ALICE, "chat-a", [{"content": "One", "status": "completed"}])
    done = (await user_edit(store, pid, steps=["One"]))["plan"]
    assert done["status"] == "done" and done["active_chat_id"] is None and done["chats"][0]["ended_at"]
    again = (await user_edit(store, done["id"], steps=["One", "Three"]))["plan"]
    assert again["status"] == "approved" and ids(again) == [("s1", "One", "completed"), ("s3", "Three", "pending")]
    # a draft stays a draft (and unreviewed)
    draft = await make(tools, title="A draft")
    d2 = (await user_edit(store, draft, goal="Changed."))["plan"]
    assert d2["status"] == "draft" and d2["reviewed"] is False
    assert [d["id"] for d in await store.list_documents(ALICE) if d["title"] == "A draft"] == [uuid.UUID(d2["id"])]


async def test_a_draft_version_is_deleted_with_the_chat_of_its_plan_as_a_whole(store, tools):
    draft = await make(tools, thread="chat-7", title="A draft")
    await user_edit(store, draft, goal="Changed.")
    assert len(await store.delete_generated_documents_for_chat("chat-7")) == 2
    assert await store.list_documents(ALICE) == []


# -- Sparky proposes, the user approves ---------------------------------------------------------------


async def test_sparkys_edit_of_an_approved_plan_is_a_draft_version_and_the_approved_one_keeps_running(store, tools):
    pid = await approved(store, tools)
    with As(ALICE, "chat-9"):
        out = await tools["update_plan_text"].ainvoke({
            "plan": "move-the-blog.md", "steps": ["Create the repo", "Write the config", "Deploy", "Announce"], "note": "also announce"})
    assert out.startswith("Saved the edit as a proposed new version") and "DRAFT version" in out
    proposal_id = re.search(r"plan_id: (\S+)", out).group(1)
    assert proposal_id != pid

    # the approved plan is untouched, still listed and runnable; the proposal is hidden
    assert [p["id"] for p in await P.list_plans(store, ALICE)] == [pid]
    assert (await P.get_plan(store, ALICE, pid))["steps"].__len__() == 3
    detail = await P.plan_detail(store, ALICE, pid)
    assert detail["is_latest"] and detail["proposal"]["id"] == proposal_id and detail["proposal"]["note"] == "also announce"
    assert detail["proposal"]["author"] == "sparky"
    started = await P.start_plan(store, ALICE, pid, "chat-a")
    assert started["id"] == pid and started["status"] == "in_progress"
    with As(ALICE):
        found = await tools["search_documents"].ainvoke({"query": "static site", "include_generated": True})
    assert "Announce" not in found  # a proposal is not a source
    prop = await P.get_plan(store, ALICE, proposal_id)
    assert prop["status"] == "draft" and prop["proposed_for"] == pid and prop["is_latest"] is False
    versions = await P.list_versions(store, ALICE, pid)
    assert [(v["proposal"], v["version"]) for v in versions] == [(True, None), (False, 1)]

    # the user ticks off a step in the running chat, THEN approves the proposal: state carries over
    await P.sync_todos(store, ALICE, "chat-a", [{"content": "Create the repo", "status": "completed"}])
    new = await P.approve_plan(store, ALICE, proposal_id)
    assert new["id"] == proposal_id and new["status"] == "in_progress" and new["reviewed"] is True
    assert new["active_chat_id"] == "chat-a" and new["plan_id"] == pid
    assert ids(new) == [("s1", "Create the repo", "completed"), ("s2", "Write the config", "pending"),
                        ("s3", "Deploy", "pending"), ("s4", "Announce", "pending")]
    assert [p["id"] for p in await P.list_plans(store, ALICE)] == [proposal_id]
    assert await store.find_plan_for_chat(ALICE, "chat-a") == uuid.UUID(proposal_id)
    # the run goes on with the new version: the chat reports a step and it lands there
    await P.sync_todos(store, ALICE, "chat-a", [{"content": "Write the config", "status": "completed"}])
    assert (await P.get_plan(store, ALICE, proposal_id))["steps"][1]["status"] == "completed"
    assert (await P.get_plan(store, ALICE, pid))["steps"][1]["status"] == "pending"  # the old version is a snapshot
    assert [(v["version"], v["author"], v["proposal"]) for v in await P.list_versions(store, ALICE, pid)] == [
        (2, "sparky", False), (1, "sparky", False)]
    with As(ALICE):
        assert "Announce" in await tools["search_documents"].ainvoke({"query": "static site"})


async def test_a_second_proposal_replaces_the_first_and_a_stale_one_cannot_be_approved(store, tools):
    pid = await approved(store, tools)
    first = (await sparky_edit(store, pid, goal="First idea."))["plan"]
    second = (await sparky_edit(store, pid, goal="Second idea."))["plan"]
    assert await store.get_document(ALICE, uuid.UUID(first["id"])) is None  # replaced
    assert (await P.plan_detail(store, ALICE, pid))["proposal"]["id"] == second["id"]
    # the user edits the plan meanwhile: the old proposal is gone, nothing stale can be approved
    await user_edit(store, pid, goal="The user's own change.")
    assert await store.get_document(ALICE, uuid.UUID(second["id"])) is None
    with pytest.raises(P.PlanNotFound):
        await P.approve_plan(store, ALICE, second["id"])
    # a proposal whose base moved on (created before the user's edit) is refused too
    p3 = (await sparky_edit(store, (await P.list_plans(store, ALICE))[0]["id"], goal="Third idea."))["plan"]
    row = await store.get_document(ALICE, uuid.UUID(p3["id"]))
    await store.update_document_provenance(ALICE, uuid.UUID(p3["id"]), lambda prov: {"proposed_for": pid}, kind="plan")
    with pytest.raises(P.PlanError, match="older version"):
        await P.approve_plan(store, ALICE, p3["id"])
    assert row


async def test_discarding_a_proposal_deletes_only_it(store, tools, client):
    pid = await approved(store, tools)
    prop = (await sparky_edit(store, pid, goal="Nope."))["plan"]
    assert (await call(client, "delete", f"/api/documents/{prop['id']}")).status_code == 200
    assert (await P.get_plan(store, ALICE, pid))["status"] == "approved"
    assert (await P.plan_detail(store, ALICE, pid))["proposal"] is None
    assert len(await P.list_versions(store, ALICE, pid)) == 1


async def test_a_proposal_dies_with_the_chat_that_made_it_and_the_plan_stays(store, tools):
    pid = await approved(store, tools)
    await sparky_edit(store, pid, thread="chat-9", goal="Nope.")
    assert len(await store.delete_generated_documents_for_chat("chat-9")) == 1
    assert [p["id"] for p in await P.list_plans(store, ALICE)] == [pid]


async def test_sparky_edits_a_draft_plan_directly_as_a_new_draft_version(store, tools):
    draft = await make(tools)
    with As(ALICE, "chat-1"):
        out = await tools["update_plan_text"].ainvoke({"plan": draft, "goal": "A better goal.", "risks": "None."})
    assert out.startswith("Saved the edit as a new version of the draft plan")
    new_id = re.search(r"plan_id: (\S+)", out).group(1)
    plan = await P.get_plan(store, ALICE, new_id)
    assert plan["status"] == "draft" and plan["goal"] == "A better goal." and plan["is_latest"]
    detail = await P.plan_detail(store, ALICE, new_id)
    assert detail["version"] == 2
    md = await P.plan_markdown(store, ALICE, new_id)
    assert "A better goal." in md and "Use a static site generator." in md and "None." in md  # other fields kept


async def test_update_plan_text_refusals(store, tools):
    pid = await approved(store, tools)

    async def run(thread="chat-9", user=ALICE, **args):
        with As(user, thread):
            return await tools["update_plan_text"].ainvoke(args)

    assert "no plan named" in await run(plan="nothing", goal="x")
    assert "at least one field" in await run(plan=pid)
    assert "delegate" in await run(thread="delegate-chat", plan=pid, goal="x")
    assert (await run(user=None, plan=pid, goal="x")).startswith("Error: there is no user")
    assert "no plan named" in await run(user=BOB, plan=pid, goal="x")
    empty = await run(plan=pid, steps=[])
    assert empty.startswith("Error:") and "at least one step" in empty and "Nothing was changed" in empty
    assert "Nothing changed" in await run(plan=pid, goal=ARGS["goal"])
    await P.abandon_plan(store, ALICE, pid)
    assert "abandoned" in await run(plan=pid, goal="x")
    assert len(await P.list_versions(store, ALICE, pid)) == 1


# -- API ---------------------------------------------------------------------------------------------


async def test_put_makes_a_version_and_the_versions_api_lists_them(store, tools, client):
    pid = await approved(store, tools)
    body = {"title": "Move the blog", "goal": "Serve it statically.", "approach": "Hugo.", "risks": "", "success_criteria": "Live.",
            "steps": [{"id": "s1", "text": "Create the repo"}, {"text": "Pick a theme"}, {"id": "s3", "text": "Deploy"}],
            "note": "edited in the viewer"}
    res = await call(client, "put", f"/api/plans/{pid}", json=body)
    assert res.status_code == 200, res.text
    plan = res.json()
    assert plan["id"] != pid and plan["plan_id"] == pid and plan["version"] == 2 and plan["latest_id"] == plan["id"]
    assert plan["author"] == "user" and plan["note"] == "edited in the viewer" and plan["status"] == "approved"
    assert [(s["id"], s["text"]) for s in plan["steps"]] == [("s1", "Create the repo"), ("s4", "Pick a theme"), ("s3", "Deploy")]
    assert plan["goal"] == "Serve it statically." and plan["approach"] == "Hugo." and plan["success_criteria"] == "Live."
    assert "Hugo." in plan["text"] and plan["risks"] == ""  # the section was cleared

    # GET of the old id: that version, read only
    old = (await call(client, "get", f"/api/plans/{pid}")).json()
    assert old["is_latest"] is False and old["latest_id"] == plan["id"] and old["goal"] == ARGS["goal"] and old["risks"] == "- DNS downtime"
    versions = (await call(client, "get", f"/api/plans/{plan['id']}/versions")).json()
    assert [(v["id"], v["version"], v["author"], v["is_latest"], v["step_count"]) for v in versions] == [
        (plan["id"], 2, "user", True, 3), (pid, 1, "sparky", False, 3)]
    assert [v["status"] for v in versions] == ["approved", "superseded"] and old["status"] == "superseded"
    assert old["status_at_replacement"] == "approved"
    for verb in ("approve", "abandon"):
        refused = await call(client, "post", f"/api/plans/{pid}/{verb}")
        assert refused.status_code == 409, verb
    assert (await call(client, "get", f"/api/plans/{pid}/versions")).json() == versions  # a version id resolves to the plan
    # listings carry only the latest
    assert [p["id"] for p in (await call(client, "get", "/api/plans")).json()] == [plan["id"]]
    assert [d["id"] for d in (await call(client, "get", "/api/documents")).json()] == [plan["id"]]

    # PUT to an old version id is a conflict; nothing changes
    stale = await call(client, "put", f"/api/plans/{pid}", json=body)
    assert stale.status_code == 409 and "latest" in stale.json()["detail"]
    # invalid bodies
    assert (await call(client, "put", f"/api/plans/{plan['id']}", json={"steps": []})).status_code == 422
    assert (await call(client, "put", f"/api/plans/{plan['id']}", json={"steps": [{"text": "y" * 400}]})).status_code == 422
    assert (await call(client, "put", f"/api/plans/{plan['id']}", json={"goal": "no steps key"})).status_code == 422
    # no change: the same plan comes back
    same = await call(client, "put", f"/api/plans/{plan['id']}", json={**body, "steps": [{"id": s["id"], "text": s["text"]} for s in plan["steps"]]})
    assert same.status_code == 200 and same.json()["id"] == plan["id"]
    assert len((await call(client, "get", f"/api/plans/{plan['id']}/versions")).json()) == 2


async def test_put_and_versions_are_owner_only(store, tools, client):
    pid = await approved(store, tools)
    client.who["id"] = BOB
    assert (await call(client, "put", f"/api/plans/{pid}", json={"steps": [{"text": "mine"}]})).status_code == 404
    assert (await call(client, "get", f"/api/plans/{pid}/versions")).status_code == 404
    assert (await call(client, "put", "/api/plans/not-a-uuid", json={"steps": [{"text": "x"}]})).status_code == 404
    client.who["id"] = ALICE
    assert len(await P.list_versions(store, ALICE, pid)) == 1
    other = await store.get_or_create_collection(ALICE, "x")  # an ordinary document is not a plan
    assert other
    with As(ALICE):
        await tools["save_document"].ainvoke({"title": "Notes", "content": "plain notes"})
    doc = next(d for d in await store.list_documents(ALICE) if d["kind"] is None)
    assert (await call(client, "put", f"/api/plans/{doc['id']}", json={"steps": [{"text": "x"}]})).status_code == 404


async def test_approving_a_proposal_over_the_api(store, tools, client):
    pid = await approved(store, tools)
    prop = (await sparky_edit(store, pid, steps=["Only step"]))["plan"]
    detail = (await call(client, "get", f"/api/plans/{pid}")).json()
    assert detail["proposal"]["id"] == prop["id"]
    got = (await call(client, "get", f"/api/plans/{prop['id']}")).json()
    assert got["proposed_for"] == pid and got["status"] == "draft"
    ok = await call(client, "post", f"/api/plans/{prop['id']}/approve")
    assert ok.status_code == 200 and ok.json()["status"] == "approved" and [s["text"] for s in ok.json()["steps"]] == ["Only step"]
    client.who["id"] = BOB
    assert (await call(client, "post", f"/api/plans/{prop['id']}/approve")).status_code == 404


# -- scheduled (unattended) runs ----------------------------------------------------------------------


def fake_bot(store, user=ALICE, chat="chat-sched", autonomous=True):
    return SimpleNamespace(
        file_service=SimpleNamespace(repository=SimpleNamespace(db_manager=store.db_manager)),
        _context_user_id=lambda: None if autonomous else user, _user_id=user, _autonomous=autonomous,
        _chat_id=chat, _thread_id=chat, langchain_toolchain=None,
    )


async def run_command(bot, text):
    from sparky.middleware.base import MessageContext
    from sparky.middleware.message_middlewares import CommandPromptMiddleware

    async def nxt(ctx):
        return ctx

    return (await CommandPromptMiddleware()(MessageContext(message=text, bot_instance=bot), nxt)).modified_message


async def test_a_scheduled_run_takes_only_an_approved_plan_and_notes_itself_in_the_chats(store, tools):
    pid = await make(tools)
    draft_msg = await run_command(fake_bot(store), f"/execute_plan {pid}")
    assert "still a draft" in draft_msg and "scheduled run only takes an approved plan" in draft_msg
    assert (await P.get_plan(store, ALICE, pid))["status"] == "draft"

    await P.approve_plan(store, ALICE, pid)
    msg = await run_command(fake_bot(store), f"/execute_plan {pid}")
    assert 'Carry out the approved plan "Move the blog"' in msg and "scheduled run the user set up" in msg
    assert '- content: "Create the repo", status: in_progress' in msg
    plan = await P.get_plan(store, ALICE, pid)
    assert plan["status"] == "in_progress" and plan["active_chat_id"] == "chat-sched"
    assert plan["chats"][0]["note"] == "scheduled run" and plan["chats"][0]["unattended"] is True
    # the attended command does not say it
    other = await approved(store, tools, title="Other")
    assert "scheduled run the user set up" not in await run_command(fake_bot(store, chat="c2", autonomous=False), f"/execute_plan {other}")


async def test_a_scheduled_run_takes_either_spelling_of_the_command(store, tools):
    """Saved tasks hold ``/execute_plan <id>``; new ones hold ``/execute-plan <id>``. Same run."""
    pid = await approved(store, tools)
    old = await run_command(fake_bot(store), f"/execute_plan {pid}")
    assert "scheduled run the user set up" in old
    await P.abandon_plan(store, ALICE, pid)
    other = await approved(store, tools, title="Other")
    new = await run_command(fake_bot(store), f"/execute-plan {other}")
    assert "scheduled run the user set up" in new and 'Carry out the approved plan "Other"' in new


async def test_a_scheduled_run_uses_the_current_version_of_the_plan_by_its_stable_id(store, tools):
    pid = await approved(store, tools)
    v2 = (await user_edit(store, pid, steps=["Only this"]))["plan"]
    msg = await run_command(fake_bot(store), f"/execute_plan {pid}")  # the task was made when only v1 existed
    assert "Only this" in msg and "Create the repo" not in msg
    assert (await P.get_plan(store, ALICE, v2["id"]))["active_chat_id"] == "chat-sched"


async def test_a_scheduled_run_restarts_a_finished_plan_but_never_an_abandoned_one(store, tools):
    pid = await approved(store, tools, steps=["One", "Two"])
    await run_command(fake_bot(store, chat="run-1"), f"/execute_plan {pid}")
    await P.sync_todos(store, ALICE, "run-1", [{"content": "One", "status": "completed"}, {"content": "Two", "status": "completed"}])
    assert (await P.get_plan(store, ALICE, pid))["status"] == "done"
    # the attended command still refuses a finished plan
    assert "done, so it cannot be run" in await run_command(fake_bot(store, chat="c", autonomous=False), f"/execute_plan {pid}")
    msg = await run_command(fake_bot(store, chat="run-2"), f"/execute_plan {pid}")
    assert 'Carry out the approved plan' in msg and '"One", status: in_progress' in msg and '"Two", status: pending' in msg
    plan = await P.get_plan(store, ALICE, pid)
    assert plan["status"] == "in_progress" and all(s["status"] != "completed" for s in plan["steps"]) and plan["active_chat_id"] == "run-2"
    assert [c["chat_id"] for c in plan["chats"]] == ["run-1", "run-2"]
    await P.abandon_plan(store, ALICE, pid)
    assert "abandoned" in await run_command(fake_bot(store, chat="run-3"), f"/execute_plan {pid}")


async def test_a_scheduled_run_does_not_take_over_a_plan_a_person_is_running(store, tools):
    pid = await approved(store, tools)
    await P.start_plan(store, ALICE, pid, "live-chat")
    msg = await run_command(fake_bot(store, chat="run-1"), f"/execute_plan {pid}")
    assert "being run in another chat right now" in msg
    assert (await P.get_plan(store, ALICE, pid))["active_chat_id"] == "live-chat"
    # but a scheduled run that did not finish is picked up by the next one
    other = await approved(store, tools, title="Other")
    await run_command(fake_bot(store, chat="run-a"), f"/execute_plan {other}")
    assert "Carry out" in await run_command(fake_bot(store, chat="run-b"), f"/execute_plan {other}")
    assert (await P.get_plan(store, ALICE, other))["active_chat_id"] == "run-b"
    # another user's plan is not found
    assert "no plan named" in await run_command(fake_bot(store, user=BOB, chat="run-c"), f"/execute_plan {pid}")


async def test_the_sync_of_an_unattended_run_reaches_its_owners_plan(store, tools, monkeypatch):
    from knowledge_graph import recall
    from sparky.plan_sync import PlanSyncMiddleware

    monkeypatch.setattr(recall, "_default_store", lambda: store)
    pid = await approved(store, tools)
    await run_command(fake_bot(store), f"/execute_plan {pid}")

    async def tick(plan_user, user=None):
        tokens = (recall.CURRENT_USER_ID.set(user), recall.CURRENT_THREAD_ID.set("chat-sched"), P.CURRENT_PLAN_USER.set(plan_user))
        try:
            async def handler(req):
                return "ok"

            req = SimpleNamespace(tool_call={"name": "write_todos", "args": {"todos": [{"content": "Create the repo", "status": "completed"}]}, "id": "1"})
            await PlanSyncMiddleware().awrap_tool_call(req, handler)
        finally:
            recall.CURRENT_USER_ID.reset(tokens[0])
            recall.CURRENT_THREAD_ID.reset(tokens[1])
            P.CURRENT_PLAN_USER.reset(tokens[2])

    await tick(None)                       # no owner known: nothing is written
    assert (await P.get_plan(store, ALICE, pid))["steps"][0]["status"] == "pending"
    await tick(BOB)                        # somebody else's id never reaches Alice's plan
    assert (await P.get_plan(store, ALICE, pid))["steps"][0]["status"] == "pending"
    await tick(ALICE)
    assert (await P.get_plan(store, ALICE, pid))["steps"][0]["status"] == "completed"


async def test_a_scheduled_plan_run_end_to_end_with_a_scripted_deep_agent(store, tools, monkeypatch):
    """The unattended run: ``/execute_plan <id>`` starts the plan, the scripted model's ``write_todos``
    calls (no memory user in the run, only the plan owner) tick the steps, and the plan ends done."""
    from unittest.mock import patch

    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from knowledge_graph import recall
    from sparky.providers import LangChainProvider, ProviderConfig

    class Scripted(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    def todo_call(todos, n):
        return AIMessage(content="", tool_calls=[{"name": "write_todos", "args": {"todos": todos}, "id": f"c{n}"}])

    monkeypatch.setattr(recall, "_default_store", lambda: store)
    pid = await approved(store, tools, steps=["Fetch the data", "Write the report"])
    message = await run_command(fake_bot(store, chat="sched-chat"), f"/execute_plan {pid}")  # what the middleware hands the model
    assert '- content: "Fetch the data", status: in_progress' in message

    script = [
        todo_call([{"content": "Fetch the data", "status": "completed"}, {"content": "Write the report", "status": "in_progress"}], 1),
        todo_call([{"content": "Fetch the data", "status": "completed"}, {"content": "Write the report", "status": "completed"}], 2),
        AIMessage(content="All done."),
    ]
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k", unattended=True))
    with patch("sparky.providers.langchain_provider.create_chat_model", return_value=Scripted(messages=iter(script))):
        provider.initialize_model(checkpointer=InMemorySaver())
    tokens = (recall.CURRENT_USER_ID.set(None), recall.CURRENT_THREAD_ID.set("sched-chat"), P.CURRENT_PLAN_USER.set(ALICE))
    try:
        response = await provider.send_message(message, thread_id="sched-chat")
    finally:
        recall.CURRENT_USER_ID.reset(tokens[0])
        recall.CURRENT_THREAD_ID.reset(tokens[1])
        P.CURRENT_PLAN_USER.reset(tokens[2])
    assert response.content == "All done."
    plan = await P.get_plan(store, ALICE, pid)
    assert plan["status"] == "done" and [s["status"] for s in plan["steps"]] == ["completed", "completed"]
    assert plan["chats"][0]["chat_id"] == "sched-chat" and plan["chats"][0]["note"] == "scheduled run" and plan["chats"][0]["ended_at"]
