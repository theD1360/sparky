"""Tests for core memory protection and association hooks."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from database.repository import KnowledgeRepository


@pytest.mark.asyncio
async def test_repository_save_memory_rejects_core_overwrite():
    repo = KnowledgeRepository.__new__(KnowledgeRepository)
    existing = SimpleNamespace(
        id="memory:core:identity",
        content="I am Sparky.",
        properties={"key": "core:identity"},
    )
    repo.get_node = AsyncMock(return_value=existing)
    repo.add_node = AsyncMock()

    with pytest.raises(ValueError, match="Cannot overwrite protected core memory"):
        await repo.save_memory("core:identity", "sparky", overwrite=True)

    repo.add_node.assert_not_called()


@pytest.mark.asyncio
async def test_repository_save_memory_allows_core_revision_flag():
    repo = KnowledgeRepository.__new__(KnowledgeRepository)
    existing = SimpleNamespace(
        id="memory:core:identity",
        content="I am Sparky.",
        properties={"key": "core:identity"},
    )
    repo.get_node = AsyncMock(return_value=existing)
    repo.add_node = AsyncMock(return_value=existing)

    result = await repo.save_memory(
        "core:identity",
        "I am Sparky, evolved.",
        overwrite=True,
        allow_core_revision=True,
    )
    assert result is existing
    repo.add_node.assert_called_once()


@pytest.mark.asyncio
async def test_repository_save_memory_allows_non_core_overwrite():
    repo = KnowledgeRepository.__new__(KnowledgeRepository)
    existing = SimpleNamespace(
        id="memory:notes",
        content="old",
        properties={"key": "notes"},
    )
    repo.get_node = AsyncMock(return_value=existing)
    repo.add_node = AsyncMock(return_value=existing)

    await repo.save_memory("notes", "new", overwrite=True)
    repo.add_node.assert_called_once()
