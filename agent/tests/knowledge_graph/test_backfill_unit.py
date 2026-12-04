"""backfill_embeddings and the CLI / handler wiring, with a fake store."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from typer.testing import CliRunner

from commands.commands import CompileGraphCommand
from commands.handlers.compile_graph import CompileGraphHandler
from knowledge_graph.backfill import backfill_embeddings

DIM = 4


class FakeStore:
    def __init__(self, rows, fail_set=()):
        self.rows = list(rows)
        self.fail_set = set(fail_set)
        self.set_calls = {}

    async def nodes_missing_embeddings(self, limit=100, session=None):
        pending = [r for r in self.rows if r["id"] not in self.set_calls]
        return pending[:limit]

    async def count_missing_embeddings(self, session=None):
        return len([r for r in self.rows if r["id"] not in self.set_calls])

    async def set_embedding(self, node_id, embedding, session=None):
        if node_id in self.fail_set:
            raise RuntimeError("db")
        self.set_calls[node_id] = list(embedding)


def row(label, summary="s", node_type="concept", namespace="domain"):
    return {
        "id": uuid.uuid4(),
        "namespace": namespace,
        "node_type": node_type,
        "label": label,
        "summary": summary,
    }


def good(texts):
    return [[1.0, float(i + 1), 0.0, 0.0] for i, _ in enumerate(texts)]


async def test_embeds_label_and_summary_and_skips_user_anchor():
    rows = [row("A", "about a"), row("B", ""), row("u", node_type="user")]
    store = FakeStore(rows)
    seen = []

    def embedder(texts):
        seen.extend(texts)
        return good(texts)

    out = await backfill_embeddings(store, embedder=embedder, embedding_dim=DIM)
    assert seen == ["A\nabout a", "B"]
    assert out["embedded"] == 2 and out["failed"] == 0
    assert rows[2]["id"] not in store.set_calls


async def test_limit_and_remaining():
    store = FakeStore([row(f"n{i}") for i in range(5)])
    out = await backfill_embeddings(store, limit=2, embedder=good, embedding_dim=DIM)
    assert out == {"embedded": 2, "failed": 0, "remaining": 3}


@pytest.mark.parametrize(
    "bad",
    [
        lambda t: [[0.0] * DIM for _ in t],
        lambda t: [[1.0] * (DIM + 1) for _ in t],
        lambda t: [[float("nan")] * DIM for _ in t],
    ],
)
async def test_invalid_vectors_are_not_written(bad):
    store = FakeStore([row("a"), row("b")])
    out = await backfill_embeddings(store, embedder=bad, embedding_dim=DIM)
    assert out["embedded"] == 0 and out["failed"] == 2 and out["remaining"] == 2
    assert store.set_calls == {}


async def test_wrong_vector_count_falls_back_to_one_by_one():
    store = FakeStore([row("a"), row("b")])
    out = await backfill_embeddings(
        store, embedder=lambda t: [[1.0] * DIM], embedding_dim=DIM
    )
    assert out == {"embedded": 2, "failed": 0, "remaining": 0}


async def test_one_bad_row_does_not_block_the_rest():
    store = FakeStore([row("bad"), row("ok")])

    def embedder(texts):
        if len(texts) > 1 or texts[0].startswith("bad"):
            raise ValueError("boom")
        return good(texts)

    out = await backfill_embeddings(store, embedder=embedder, embedding_dim=DIM)
    assert out == {"embedded": 1, "failed": 1, "remaining": 1}


async def test_never_raises_on_store_or_embedder_errors():
    store = FakeStore([row("a")], fail_set=())
    store.fail_set = {store.rows[0]["id"]}
    out = await backfill_embeddings(store, embedder=good, embedding_dim=DIM)
    assert out["failed"] == 1

    class Broken:
        async def nodes_missing_embeddings(self, **kw):
            raise RuntimeError("down")

        async def count_missing_embeddings(self):
            raise RuntimeError("down")

    out = await backfill_embeddings(Broken(), embedding_dim=DIM)
    assert out == {"embedded": 0, "failed": 0, "remaining": -1}


async def test_timeout_is_counted_as_failure(monkeypatch):
    import time

    monkeypatch.setenv("SPARKY_COMPILER_EMBED_TIMEOUT_SECONDS", "0.05")
    store = FakeStore([row("a")])

    def slow(texts):
        time.sleep(0.3)
        return good(texts)

    out = await backfill_embeddings(store, embedder=slow, embedding_dim=DIM)
    assert out["embedded"] == 0 and out["failed"] == 1


# -- wiring -----------------------------------------------------------------


async def _run_handler(compile_result):
    cmd = CompileGraphCommand(thread_id="t", checkpoint_id="c", user_id="u")
    with (
        patch(
            "commands.handlers.compile_graph._get_connected_db_manager",
            new=AsyncMock(return_value=object()),
        ),
        patch(
            "knowledge_graph.compiler.GraphCompiler.compile",
            new=AsyncMock(return_value=compile_result),
        ),
        patch(
            "knowledge_graph.backfill.backfill_embeddings",
            new=AsyncMock(return_value={"embedded": 1, "failed": 0, "remaining": 0}),
        ) as bf,
    ):
        result = await CompileGraphHandler().process(cmd)
    return result, bf


async def test_handler_runs_one_backfill_batch_after_successful_compile():
    result, bf = await _run_handler({"status": "compiled"})
    assert result == {"status": "compiled"}
    bf.assert_awaited_once()


async def test_handler_skips_backfill_when_not_compiled():
    _, bf = await _run_handler({"status": "skipped", "reason": "empty"})
    bf.assert_not_awaited()


async def test_handler_survives_backfill_failure():
    cmd = CompileGraphCommand(thread_id="t", checkpoint_id="c", user_id="u")
    with (
        patch(
            "commands.handlers.compile_graph._get_connected_db_manager",
            new=AsyncMock(return_value=object()),
        ),
        patch(
            "knowledge_graph.compiler.GraphCompiler.compile",
            new=AsyncMock(return_value={"status": "compiled"}),
        ),
        patch(
            "knowledge_graph.backfill.backfill_embeddings",
            new=AsyncMock(side_effect=RuntimeError("x")),
        ),
    ):
        assert await CompileGraphHandler().process(cmd) == {"status": "compiled"}


def _cli(args, batches):
    from cli.db import db

    class DM:
        closed = False

        async def close(self):
            DM.closed = True

    fake = AsyncMock(side_effect=batches)
    with (
        patch(
            "commands.handlers.compile_graph._get_connected_db_manager",
            new=AsyncMock(return_value=DM()),
        ),
        patch("knowledge_graph.backfill.backfill_embeddings", new=fake),
    ):
        res = CliRunner().invoke(db, ["backfill-embeddings", *args])
    return res, fake, DM


def test_cli_single_batch_by_default():
    res, fake, dm = _cli(
        ["--limit", "7"], [{"embedded": 7, "failed": 0, "remaining": 5}]
    )
    assert res.exit_code == 0, res.output
    assert fake.await_count == 1 and fake.await_args.kwargs["limit"] == 7
    assert dm.closed


def test_cli_all_loops_until_a_batch_embeds_nothing():
    batches = [
        {"embedded": 3, "failed": 0, "remaining": 2},
        {"embedded": 2, "failed": 0, "remaining": 0},
        {"embedded": 0, "failed": 0, "remaining": 0},
    ]
    res, fake, _ = _cli(["--all", "--limit", "3"], batches)
    assert res.exit_code == 0, res.output
    assert fake.await_count == 3
