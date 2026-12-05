"""Tests for the middleware system."""

import pytest
from src.sparky.middleware import (
    BaseMiddleware,
    NextMiddleware,
    ToolCallContext,
)
from src.sparky.tool_registry import ToolResult


class TestMiddleware:
    """Test suite for middleware functionality."""

    @pytest.mark.asyncio
    async def test_tool_call_context_creation(self):
        """Test that ToolCallContext can be created with basic parameters."""
        context = ToolCallContext(
            tool_name="test_tool",
            tool_args={"arg1": "value1"},
        )
        assert context.tool_name == "test_tool"
        assert context.tool_args == {"arg1": "value1"}
        assert context.result is None
        assert context.bot_instance is None

    @pytest.mark.asyncio
    async def test_simple_middleware_chain(self):
        """Test that a simple middleware chain executes properly."""

        class LoggingMiddleware(BaseMiddleware):
            def __init__(self):
                self.called = False

            async def __call__(
                self, context: ToolCallContext, next_call: NextMiddleware
            ) -> ToolCallContext:
                self.called = True
                context.tool_args["logged"] = True
                return await next_call(context)

        # Create middleware instance
        logging_mw = LoggingMiddleware()

        # Create a mock "next" function that simulates tool execution
        async def final_action(ctx: ToolCallContext) -> ToolCallContext:
            ctx.result = ToolResult(status="success", result="executed")
            return ctx

        # Execute the middleware chain
        context = ToolCallContext(tool_name="test", tool_args={})
        result_context = await logging_mw(context, final_action)

        assert logging_mw.called
        assert result_context.tool_args.get("logged") is True
        assert result_context.result.status == "success"
        assert result_context.result.result == "executed"

    @pytest.mark.asyncio
    async def test_multiple_middleware_chain(self):
        """Test that multiple middlewares can be chained together."""

        class Middleware1(BaseMiddleware):
            async def __call__(
                self, context: ToolCallContext, next_call: NextMiddleware
            ) -> ToolCallContext:
                context.tool_args["mw1"] = True
                return await next_call(context)

        class Middleware2(BaseMiddleware):
            async def __call__(
                self, context: ToolCallContext, next_call: NextMiddleware
            ) -> ToolCallContext:
                context.tool_args["mw2"] = True
                return await next_call(context)

        # Create middleware instances
        mw1 = Middleware1()
        mw2 = Middleware2()

        # Create final action
        async def final_action(ctx: ToolCallContext) -> ToolCallContext:
            ctx.result = ToolResult(status="success", result="done")
            return ctx

        # Chain them manually: mw1 -> mw2 -> final
        async def mw2_with_final(ctx):
            return await mw2(ctx, final_action)

        context = ToolCallContext(tool_name="test", tool_args={})
        result_context = await mw1(context, mw2_with_final)

        # Both middlewares should have executed
        assert result_context.tool_args.get("mw1") is True
        assert result_context.tool_args.get("mw2") is True
        assert result_context.result.status == "success"
