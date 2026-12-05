"""Agent scheduling tools: scoped to the asking user, absent from unattended runs."""

import json
from types import SimpleNamespace

import pytest

from knowledge_graph.recall import CURRENT_USER_ID, CURRENT_USER_TEXT
from services.schedule_tools import SCHEDULE_TOOL_NAMES, build_schedule_tools


class FakeService:
    def __init__(self):
        self.tasks = {}  # (user, id) -> task
        self.calls = []

    async def list(self, user_id):
        return [t for (u, _), t in self.tasks.items() if u == user_id]

    async def create(self, user_id, spec):
        if spec["schedule"]["kind"] == "bad":
            raise ValueError("schedule.kind must be one of cron, once, interval")
        tid = f"t{len(self.tasks) + 1}"
        self.tasks[(user_id, tid)] = {"id": tid, **spec}
        return self.tasks[(user_id, tid)]

    async def update(self, user_id, task_id, patch):
        self.calls.append(("update", user_id, task_id, patch))
        if (user_id, task_id) not in self.tasks:
            raise KeyError(task_id)
        self.tasks[(user_id, task_id)].update(patch)
        return self.tasks[(user_id, task_id)]

    async def delete(self, user_id, task_id):
        if (user_id, task_id) not in self.tasks:
            raise KeyError(task_id)
        del self.tasks[(user_id, task_id)]

    async def run_now(self, user_id, task_id, trigger="manual"):
        if (user_id, task_id) not in self.tasks:
            raise KeyError(task_id)
        self.calls.append(("run", user_id, task_id, trigger))
        return "run-1"

    async def list_runs(self, *a, **k):
        return []


@pytest.fixture
def tools():
    service = FakeService()
    built = {t.name: t for t in build_schedule_tools(lambda: service)}
    return service, built


def as_user(user, text="please schedule it"):
    return CURRENT_USER_ID.set(user), CURRENT_USER_TEXT.set(text)


def reset(tokens):
    CURRENT_USER_ID.reset(tokens[0])
    CURRENT_USER_TEXT.reset(tokens[1])


async def call(tool, **kw):
    return await tool.ainvoke(kw)


def test_tool_names():
    assert {t.name for t in build_schedule_tools(lambda: None)} == set(SCHEDULE_TOOL_NAMES)


async def test_tools_only_touch_the_asking_users_tasks(tools):
    service, t = tools
    tok = as_user("alice")
    try:
        created = json.loads(
            await call(t["create_schedule"], name="n", prompt="p", kind="cron", cron="0 9 * * *", timezone="Europe/Madrid")
        )
        assert created["task"]["schedule"] == {"kind": "cron", "timezone": "Europe/Madrid", "cron": "0 9 * * *"}
        assert [x["id"] for x in json.loads(await call(t["list_schedules"]))["tasks"]] == ["t1"]
    finally:
        reset(tok)
    tok = as_user("bob")
    try:
        assert json.loads(await call(t["list_schedules"]))["tasks"] == []
        assert "no such scheduled task" in await call(t["delete_schedule"], task_id="t1")
        assert "no such scheduled task" in await call(t["update_schedule"], task_id="t1", enabled=False)
        assert "no such scheduled task" in await call(t["run_schedule_now"], task_id="t1")
    finally:
        reset(tok)
    assert ("alice", "t1") in service.tasks  # untouched


async def test_run_now_uses_the_agent_trigger(tools):
    service, t = tools
    tok = as_user("alice")
    try:
        await call(t["create_schedule"], name="n", prompt="p", kind="interval", interval_seconds=900)
        assert json.loads(await call(t["run_schedule_now"], task_id="t1"))["run_id"] == "run-1"
    finally:
        reset(tok)
    assert ("run", "alice", "t1", "agent") in service.calls


async def test_update_maps_arguments_to_a_patch(tools):
    service, t = tools
    tok = as_user("alice")
    try:
        await call(t["create_schedule"], name="n", prompt="p", kind="cron", cron="0 9 * * *")
        await call(t["update_schedule"], task_id="t1", enabled=False)
        await call(t["update_schedule"], task_id="t1", kind="cron", cron="0 10 * * *", timezone="Asia/Tokyo")
        assert "nothing to update" in await call(t["update_schedule"], task_id="t1")
    finally:
        reset(tok)
    assert service.calls[0][3] == {"enabled": False}
    assert service.calls[1][3] == {"schedule": {"kind": "cron", "timezone": "Asia/Tokyo", "cron": "0 10 * * *"}}


async def test_tools_refuse_without_a_user_as_in_autonomous_runs(tools):
    service, t = tools
    assert CURRENT_USER_ID.get() is None
    for name, kw in (
        ("list_schedules", {}),
        ("create_schedule", {"name": "n", "prompt": "p", "kind": "cron", "cron": "0 9 * * *"}),
        ("delete_schedule", {"task_id": "t1"}),
        ("run_schedule_now", {"task_id": "t1"}),
    ):
        assert "not available" in await call(t[name], **kw)
    assert service.tasks == {}


async def test_changes_need_a_user_typed_message(tools):
    service, t = tools
    tok = as_user("alice", text="")
    try:
        assert "not available" in await call(
            t["create_schedule"], name="n", prompt="p", kind="cron", cron="0 9 * * *"
        )
        assert json.loads(await call(t["list_schedules"]))["tasks"] == []  # reading is fine
    finally:
        reset(tok)
    assert service.tasks == {}


async def test_validation_errors_are_reported_to_the_model(tools):
    _, t = tools
    tok = as_user("alice")
    try:
        out = await call(t["create_schedule"], name="n", prompt="p", kind="bad")
    finally:
        reset(tok)
    assert out.startswith("Error:") and "kind" in out


async def test_not_available_when_no_service_is_registered():
    tools = {t.name: t for t in build_schedule_tools(lambda: None)}
    tok = as_user("alice")
    try:
        assert "not available" in await call(tools["list_schedules"])
    finally:
        reset(tok)


# -- which agents get the tools -----------------------------------------------------


def _provider(**cfg):
    from sparky.providers.base import ProviderConfig
    from sparky.providers.langchain_provider import LangChainProvider

    provider = object.__new__(LangChainProvider)
    provider.config = ProviderConfig(model_name="x", **cfg)
    return provider


def test_interactive_agents_get_the_tools_only_when_a_service_is_registered():
    from services.scheduled_tasks_protocol import register_scheduled_task_service

    provider = _provider()
    assert provider._with_schedule_tools([]) == []
    register_scheduled_task_service(FakeService())
    try:
        assert {t.name for t in provider._with_schedule_tools([])} == set(SCHEDULE_TOOL_NAMES)
    finally:
        register_scheduled_task_service(None)


@pytest.mark.parametrize("cfg", [{"unattended": True}, {"schedule_tools": False}])
def test_unattended_and_autonomous_agents_never_get_the_tools(cfg):
    from services.scheduled_tasks_protocol import register_scheduled_task_service

    register_scheduled_task_service(FakeService())
    try:
        assert _provider(**cfg)._with_schedule_tools(None) is None
    finally:
        register_scheduled_task_service(None)


def test_sub_agents_never_get_the_tools():
    from langchain_core.tools import StructuredTool

    from sparky.providers.langchain_provider import LangChainProvider

    def mk(name):
        return StructuredTool.from_function(func=lambda: "x", name=name, description=name)

    wrapped = [mk("web_fetch"), mk("read_stuff")] + [mk(n) for n in SCHEDULE_TOOL_NAMES]
    specs = LangChainProvider._resolve_subagents(None, wrapped)
    assert specs
    for spec in specs:
        names = {t.name for t in spec["tools"]}
        assert not names & set(SCHEDULE_TOOL_NAMES), spec["name"]
    assert any("web_fetch" in {t.name for t in s["tools"]} for s in specs)


def test_unattended_runs_have_a_tighter_model_call_limit(monkeypatch):
    from sparky.agent_runtime import build_call_limits

    monkeypatch.delenv("SPARKY_SCHED_MAX_MODEL_CALLS", raising=False)
    monkeypatch.delenv("SPARKY_MAX_MODEL_CALLS", raising=False)

    def model_limit(**kw):
        mw = [m for m in build_call_limits(**kw) if type(m).__name__ == "ModelCallLimitMiddleware"]
        return mw[0].run_limit

    assert model_limit() == 150 and model_limit(unattended=True) == 60
    monkeypatch.setenv("SPARKY_SCHED_MAX_MODEL_CALLS", "10")
    assert model_limit(unattended=True) == 10 and model_limit() == 150


def test_unattended_backend_has_no_execute_tool():
    from sparky.agent_runtime import build_backend

    backend = build_backend("filesystem")
    default = backend.default
    assert type(default).__name__ == "FilesystemBackend"
    assert not hasattr(default, "execute")
