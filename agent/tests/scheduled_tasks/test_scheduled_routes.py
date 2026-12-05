"""HTTP API: shapes, ownership 404s, preview, and the chat-list marker (real Postgres)."""

from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sched_helpers import user_ns

from middleware.auth_middleware import get_current_user
from servers.chat.routes.scheduled_tasks import router as tasks_router
from servers.chat.routes.user import router as user_router

pytestmark = pytest.mark.integration

BODY = {
    "name": "Digest",
    "prompt": "Reply with the single word pong",
    "schedule": {"kind": "cron", "cron": "0 9 * * 1-5", "timezone": "Europe/Madrid"},
}


@pytest_asyncio.fixture
async def api(db, dispatched):
    app = FastAPI()
    app.include_router(tasks_router)
    app.include_router(user_router)
    current = {"id": None}
    app.dependency_overrides[get_current_user] = lambda: user_ns(current["id"])

    class Client:
        def __init__(self):
            self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

        def as_user(self, user_id):
            current["id"] = user_id
            return self.http

    client = Client()
    yield client
    await client.http.aclose()


async def test_full_flow_and_shapes(api, make_user):
    http = api.as_user(await make_user())
    r = await http.post("/api/scheduled-tasks", json=BODY)
    assert r.status_code == 201
    task = r.json()
    assert set(task) >= {
        "id", "name", "prompt", "schedule", "enabled", "model", "chat_mode", "next_run_at",
        "last_run_at", "last_status", "human_schedule", "continue_chat_id", "created_at", "updated_at",
    }
    assert task["schedule"] == BODY["schedule"] and task["human_schedule"] == "Weekdays at 09:00 (Europe/Madrid)"
    tid = task["id"]

    assert (await http.get("/api/scheduled-tasks")).json() == {"tasks": [task]}
    assert (await http.get(f"/api/scheduled-tasks/{tid}")).json() == task

    patched = (await http.patch(f"/api/scheduled-tasks/{tid}", json={"name": "Renamed"})).json()
    assert patched["name"] == "Renamed" and patched["schedule"] == task["schedule"]

    paused = (await http.post(f"/api/scheduled-tasks/{tid}/pause")).json()
    assert paused["enabled"] is False and paused["next_run_at"] is None
    resumed = (await http.post(f"/api/scheduled-tasks/{tid}/resume")).json()
    assert resumed["enabled"] is True and resumed["next_run_at"]

    run = await http.post(f"/api/scheduled-tasks/{tid}/run")
    assert run.status_code == 202 and list(run.json()) == ["run_id"]
    run_id = run.json()["run_id"]
    assert (await http.post(f"/api/scheduled-tasks/{tid}/run")).status_code == 409

    runs = (await http.get(f"/api/scheduled-tasks/{tid}/runs?limit=5")).json()["runs"]
    assert [x["id"] for x in runs] == [run_id]
    assert set(runs[0]) >= {
        "id", "task_id", "task_name", "scheduled_for", "started_at", "finished_at",
        "status", "chat_id", "error", "trigger",
    }
    assert runs[0]["status"] == "queued" and runs[0]["trigger"] == "manual"
    feed = (await http.get("/api/scheduled-task-runs?status=queued&limit=10")).json()["runs"]
    assert [x["id"] for x in feed] == [run_id]
    assert (await http.get("/api/scheduled-task-runs?status=failed")).json() == {"runs": []}

    assert (await http.delete(f"/api/scheduled-tasks/{tid}")).json() == {"ok": True}
    assert (await http.get(f"/api/scheduled-tasks/{tid}")).status_code == 404


async def test_foreign_ids_are_404_everywhere(api, make_user):
    owner, intruder = await make_user(), await make_user()
    tid = (await api.as_user(owner).post("/api/scheduled-tasks", json=BODY)).json()["id"]
    http = api.as_user(intruder)
    checks = [
        ("get", f"/api/scheduled-tasks/{tid}", None),
        ("patch", f"/api/scheduled-tasks/{tid}", {"name": "x"}),
        ("delete", f"/api/scheduled-tasks/{tid}", None),
        ("post", f"/api/scheduled-tasks/{tid}/run", None),
        ("post", f"/api/scheduled-tasks/{tid}/pause", None),
        ("post", f"/api/scheduled-tasks/{tid}/resume", None),
        ("get", f"/api/scheduled-tasks/{tid}/runs", None),
    ]
    for method, url, body in checks:
        r = await http.request(method, url, json=body)
        assert r.status_code == 404, (method, url)
    assert (await http.get("/api/scheduled-tasks")).json() == {"tasks": []}
    assert (await api.as_user(owner).get(f"/api/scheduled-tasks/{tid}")).json()["name"] == "Digest"


async def test_validation_errors(api, make_user):
    http = api.as_user(await make_user())
    too_often = {**BODY, "schedule": {"kind": "cron", "cron": "* * * * *", "timezone": "UTC"}}
    r = await http.post("/api/scheduled-tasks", json=too_often)
    assert r.status_code == 400 and "too often" in r.json()["detail"]
    bad_kind = {**BODY, "schedule": {"kind": "weekly", "timezone": "UTC"}}
    assert (await http.post("/api/scheduled-tasks", json=bad_kind)).status_code == 422
    bad_tz = {**BODY, "schedule": {"kind": "cron", "cron": "0 9 * * *", "timezone": "Nope/Zone"}}
    assert (await http.post("/api/scheduled-tasks", json=bad_tz)).status_code == 400


async def test_preview(api, make_user):
    http = api.as_user(await make_user())
    r = await http.post("/api/scheduled-tasks/preview", json={"schedule": BODY["schedule"]})
    assert r.status_code == 200
    out = r.json()
    assert len(out["next_runs"]) == 3 and out["human_schedule"].startswith("Weekdays at 09:00")
    bad = await http.post(
        "/api/scheduled-tasks/preview",
        json={"schedule": {"kind": "cron", "cron": "bogus", "timezone": "UTC"}},
    )
    assert bad.status_code == 400
    assert (await http.get("/api/scheduled-tasks")).json() == {"tasks": []}


async def test_chat_list_marks_scheduled_run_chats(api, make_user, db):
    from database.repository import KnowledgeRepository
    from services.agent_task_executor import AgentTaskExecutor

    user = await make_user()
    http = api.as_user(user)
    repo = KnowledgeRepository(db)
    await repo.create_chat("plain-chat", "Plain", user)

    executor = AgentTaskExecutor(toolchain=None, task_queue=SimpleNamespace(repository=None))
    await executor.prepare_scheduled_chat(
        user_id=user, chat_id="run-chat", chat_name="Digest · Dec 04, 09:00", task_id="T1", run_id="R1"
    )
    assert await executor.chat_exists("run-chat") and not await executor.chat_exists("nope")

    chats = {c["chat_id"]: c for c in (await http.get(f"/api/user/{user}/chats")).json()["chats"]}
    assert chats["plain-chat"]["scheduled_task"] is None
    assert chats["run-chat"]["scheduled_task"] == {"task_id": "T1", "run_id": "R1"}
    assert chats["run-chat"]["chat_name"] == "Digest · Dec 04, 09:00"

    # a continue-mode task re-stamps the same chat with its latest run
    await executor.prepare_scheduled_chat(
        user_id=user, chat_id="run-chat", chat_name="ignored", task_id="T1", run_id="R2"
    )
    chats = {c["chat_id"]: c for c in (await http.get(f"/api/user/{user}/chats")).json()["chats"]}
    assert chats["run-chat"]["scheduled_task"] == {"task_id": "T1", "run_id": "R2"}


async def test_run_chat_cannot_be_prepared_for_another_users_chat(make_user, db):
    from database.repository import KnowledgeRepository
    from services.agent_task_executor import AgentTaskExecutor

    owner, other = await make_user(), await make_user()
    await KnowledgeRepository(db).create_chat("owned", "Owned", owner)
    with pytest.raises(PermissionError):
        await AgentTaskExecutor(toolchain=None, task_queue=SimpleNamespace(repository=None)).prepare_scheduled_chat(
            user_id=other, chat_id="owned", chat_name="x", task_id="T", run_id="R"
        )
