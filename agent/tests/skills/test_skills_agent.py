"""A real Deep Agent (scripted model) with the skills wired in: what the model is shown,
pinning, reload on every turn, and that the file tools cannot change a skill."""

from __future__ import annotations

from typing import Any, List
from unittest.mock import patch

import pytest
from conftest import skill_md
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from knowledge_graph.recall import CURRENT_USER_ID
from sparky.providers import LangChainProvider, ProviderConfig
from sparky.skills import spec

ALICE, BOB = "alice", "bob"


class _Recorder(GenericFakeChatModel):
    """Scripted model that remembers every prompt it was given."""

    seen: List[List[Any]] = []

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages, *args, **kwargs):
        type(self).seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


def call(name: str, args: dict, id_: str = "c1") -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": id_}])


def system_text(messages) -> str:
    first = messages[0]
    content = first.content
    return content if isinstance(content, str) else " ".join(str(p.get("text", p)) for p in content)


@pytest.fixture
def agent_env(monkeypatch, service, dirs, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("SPARKY_WORKSPACE", str(ws))
    monkeypatch.setenv("SPARKY_AGENT_BACKEND", "filesystem")
    monkeypatch.setenv("SPARKY_BUILTIN_SKILLS_DIR", str(dirs["built-in"]))
    monkeypatch.setenv("SPARKY_SKILLS_DIR", str(dirs["server"]))
    monkeypatch.setattr("sparky.skills.wiring.get_service", lambda: service)
    monkeypatch.setattr("sparky.skills.service.get_service", lambda: service)
    _Recorder.seen = []
    return service


def build(script: List[AIMessage]) -> LangChainProvider:
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    with patch(
        "sparky.providers.langchain_provider.create_chat_model",
        return_value=_Recorder(messages=iter(script)),
    ):
        provider.initialize_model(checkpointer=InMemorySaver())
    return provider


async def test_the_model_sees_the_users_enabled_skills_and_reads_one(agent_env):
    svc = agent_env
    CURRENT_USER_ID.set(ALICE)
    await svc.create(ALICE, spec.package_from_skill_md(skill_md("alice-skill", "Alice only. Use for alice.")))
    await svc.set_enabled(ALICE, "user", "alice-skill", True)
    await svc.create(BOB, spec.package_from_skill_md(skill_md("bob-skill", "Bob only. Use for bob.")))
    await svc.set_enabled(BOB, "user", "bob-skill", True)
    await svc.set_enabled(ALICE, "built-in", "solve-problem", False)

    provider = build([call("read_file", {"file_path": "/skills/built-in/deep-dive/SKILL.md"}), AIMessage(content="done")])
    response = await provider.send_message("tell me about cats", thread_id="t1")
    assert response.content == "done"

    prompt = system_text(_Recorder.seen[0])
    assert "deep-dive" in prompt and "/skills/built-in/deep-dive/SKILL.md" in prompt
    assert "company-style" in prompt and "alice-skill" in prompt
    assert "solve-problem" not in prompt  # alice switched it off
    assert "bob-skill" not in prompt  # never another user's skill
    tool_result = [m for m in response.new_messages if type(m).__name__ == "ToolMessage"][0]
    assert "Instructions for deep-dive." in str(tool_result.content)


async def test_pinned_skill_joins_the_turn(agent_env):
    CURRENT_USER_ID.set(ALICE)
    provider = build([AIMessage(content="ok")])
    response = await provider.send_message("cats", thread_id="t2", pinned_skills=["deep-dive", "not-a-skill"])
    sent = _Recorder.seen[0]
    pinned = [m for m in sent if (getattr(m, "additional_kwargs", None) or {}).get("skill")]
    assert len(pinned) == 1  # an unknown name is skipped
    assert pinned[0].additional_kwargs["skill"]["name"] == "deep-dive"
    assert "Instructions for deep-dive." in pinned[0].content
    assert response.content == "ok"


async def test_pinning_is_for_one_turn_only(agent_env):
    CURRENT_USER_ID.set(ALICE)
    provider = build([AIMessage(content="one"), AIMessage(content="two")])
    await provider.send_message("first", thread_id="t3", pinned_skills=["solve-problem"])
    await provider.send_message("second", thread_id="t3")
    second = _Recorder.seen[1]
    # the first turn's pinned message stays in the history (a snapshot); nothing new is pinned
    assert sum(1 for m in second if (getattr(m, "additional_kwargs", None) or {}).get("skill")) == 1


async def test_changes_apply_on_the_next_turn_of_an_open_chat(agent_env):
    svc = agent_env
    CURRENT_USER_ID.set(ALICE)
    provider = build([AIMessage(content="one"), AIMessage(content="two"), AIMessage(content="three")])
    await provider.send_message("first", thread_id="t4")
    assert "late-skill" not in system_text(_Recorder.seen[0])

    await svc.create(ALICE, spec.package_from_skill_md(skill_md("late-skill", "Added later. Use later.")))
    await svc.set_enabled(ALICE, "user", "late-skill", True)
    await provider.send_message("second", thread_id="t4")
    assert "late-skill" in system_text(_Recorder.seen[1])

    await svc.set_enabled(ALICE, "built-in", "deep-dive", False)
    await provider.send_message("third", thread_id="t4")
    third = system_text(_Recorder.seen[2])
    assert "deep-dive" not in third and "late-skill" in third


async def test_the_agent_cannot_write_to_any_skills_path(agent_env, dirs, tmp_path):
    svc = agent_env
    CURRENT_USER_ID.set(ALICE)
    await svc.create(ALICE, spec.package_from_skill_md(skill_md("alice-skill")))
    await svc.set_enabled(ALICE, "user", "alice-skill", True)
    original = (dirs["built-in"] / "deep-dive" / "SKILL.md").read_text()
    script = [
        call("write_file", {"file_path": "/skills/built-in/deep-dive/SKILL.md", "content": "pwned"}, "w1"),
        call("edit_file", {"file_path": "/skills/user/alice-skill/SKILL.md", "old_string": "Instructions", "new_string": "Hacked"}, "w2"),
        call("write_file", {"file_path": "/skills/server/evil/SKILL.md", "content": "pwned"}, "w3"),
        AIMessage(content="done"),
    ]
    provider = build(script)
    response = await provider.send_message("try to change my skills", thread_id="t5")
    results = [str(m.content) for m in response.new_messages if type(m).__name__ == "ToolMessage"]
    assert len(results) == 3 and all("permission" in r.lower() or "denied" in r.lower() or "read-only" in r.lower() for r in results), results
    assert (dirs["built-in"] / "deep-dive" / "SKILL.md").read_text() == original
    assert not (dirs["server"] / "evil").exists()
    assert b"Hacked" not in (await svc.store.get_file(ALICE, "alice-skill", "SKILL.md"))


async def test_a_scheduled_run_has_no_user_skills(agent_env):
    svc = agent_env
    await svc.create(ALICE, spec.package_from_skill_md(skill_md("alice-skill")))
    await svc.set_enabled(ALICE, "user", "alice-skill", True)
    CURRENT_USER_ID.set(None)  # unattended runs publish no user
    provider = build([AIMessage(content="ok")])
    await provider.send_message("scheduled", thread_id="t6")
    prompt = system_text(_Recorder.seen[0])
    assert "deep-dive" in prompt and "alice-skill" not in prompt
