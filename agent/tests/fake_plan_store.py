"""An in-memory stand-in for the few ``KGStore`` methods the plan run log and the per-turn plan
context use, so those tests run without a database (CI's agent job has none)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional


class FakePlanStore:
    def __init__(self) -> None:
        self.docs: Dict[uuid.UUID, Dict[str, Any]] = {}
        self.owners: Dict[uuid.UUID, str] = {}
        self.delegates: set = set()

    def add_plan(
        self,
        user: str,
        steps: List[str],
        *,
        status: str = "in_progress",
        active: Optional[str] = "chat-1",
        title: str = "Move the blog",
        finished_ago: Optional[int] = None,
        **extra: Any,
    ) -> uuid.UUID:
        pid = uuid.uuid4()
        prov: Dict[str, Any] = {
            "kind": "plan", "title": title, "goal": "Goal", "plan_status": status, "active_chat_id": active,
            "steps": [
                {"id": f"s{i}", "text": t, "status": "pending", "note": "", "updated_at": None}
                for i, t in enumerate(steps, 1)
            ],
            "chats": [{"chat_id": active, "started_at": "2026-01-01T00:00:00+00:00", "ended_at": None}] if active else [],
            "step_seq": len(steps),
        }
        if finished_ago is not None:
            when = datetime.now(timezone.utc) - timedelta(seconds=finished_ago)
            prov["finished_at"] = when.isoformat()
        prov.update(extra)
        self.docs[pid], self.owners[pid] = prov, user
        return pid

    def prov(self, pid: uuid.UUID) -> Dict[str, Any]:
        return self.docs[pid]

    async def chat_delegate(self, thread_id: str) -> bool:
        return thread_id in self.delegates

    async def find_plan_for_chat(self, user_id: str, chat_id: str) -> Optional[uuid.UUID]:
        base = str(chat_id).split(":task:", 1)[0]
        for pid, prov in self.docs.items():
            if self.owners[pid] == user_id and prov.get("active_chat_id") == base:
                return pid
        return None

    async def find_finished_plan_for_chat(self, user_id: str, chat_id: str, within: int = 600) -> Optional[uuid.UUID]:
        base = str(chat_id).split(":task:", 1)[0]
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=within)
        for pid, prov in self.docs.items():
            if (
                self.owners[pid] == user_id and prov.get("plan_status") == "done" and prov.get("finished_at")
                and datetime.fromisoformat(prov["finished_at"]) >= cutoff
                and any(c.get("chat_id") == base for c in prov.get("chats") or [])
            ):
                return pid
        return None

    async def get_document(self, user_id: str, doc_id: uuid.UUID) -> Optional[Dict[str, Any]]:
        if self.owners.get(doc_id) != user_id:
            return None
        return {"id": doc_id, "filename": "plan.md", **self.docs[doc_id]}

    async def update_document_provenance(
        self, user_id: str, doc_id: uuid.UUID, change: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]], *, kind: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        if self.owners.get(doc_id) != user_id:
            return None
        prov = dict(self.docs[doc_id])
        if kind and prov.get("kind") != kind:
            return None
        patch = change(prov)
        if not patch:
            return prov
        for key, value in patch.items():
            if value is None:
                prov.pop(key, None)
            else:
                prov[key] = value
        self.docs[doc_id] = prov
        return prov
