"""The ``@mcp_tool`` decorator: scope check, role re-check, audit and error shaping.

Add a tool by creating ``tools_<area>.py`` in this package and decorating an async
function::

    @mcp_tool(scope="chats:read", read_only=True)
    async def my_tool(chat_id: str) -> dict[str, Any]:
        p = principal()          # the authenticated user: never trust an argument
        ...
        return {"ok": True}      # or: raise ToolError("not_found", "no such chat")

Modules named ``tools_*.py`` are imported automatically when the MCP app is built, so
nothing else needs registering.
"""

from __future__ import annotations

import contextvars
import functools
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.types import ToolAnnotations

from . import config
from .audit import write_audit
from .identity import load_user_state

logger = logging.getLogger("sparky.mcp.audit")


class ToolError(Exception):
    """Raise inside a tool to return ``{"error": {"code", "message"}}``."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def error_result(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


@dataclass(frozen=True)
class Principal:
    """Who is calling: derived from the token and the live account, never from arguments."""

    user_id: str
    username: str
    roles: List[str]
    scopes: List[str]
    client_id: str
    client_name: Optional[str] = None

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles


_current: contextvars.ContextVar[Optional[Principal]] = contextvars.ContextVar(
    "sparky_mcp_principal", default=None
)


def principal() -> Principal:
    """The authenticated caller of the running tool (only valid inside ``@mcp_tool``)."""
    p = _current.get()
    if p is None:  # pragma: no cover - the decorator always sets it
        raise ToolError("unauthenticated", "no authenticated principal")
    return p


@dataclass
class ToolSpec:
    fn: Callable[..., Any]
    name: str
    title: Optional[str]
    description: Optional[str]
    scope: str
    admin: bool
    annotations: ToolAnnotations


_REGISTRY: List[ToolSpec] = []


def registered_tools() -> List[ToolSpec]:
    return list(_REGISTRY)


async def _client_name(client_id: str) -> Optional[str]:
    from . import store

    try:
        info = await store.load_client(client_id)
    except Exception:  # pragma: no cover
        return None
    return (info or {}).get("client_name")


def mcp_tool(
    *,
    scope: str,
    admin: bool = False,
    name: Optional[str] = None,
    title: Optional[str] = None,
    description: Optional[str] = None,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
):
    """Register an audited MCP tool that needs ``scope`` (and the admin role if ``admin``)."""
    if scope not in config.SCOPES:
        raise ValueError(f"unknown scope {scope!r}")

    def decorator(fn: Callable[..., Any]):
        tool_name = name or fn.__name__

        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            started = time.monotonic()
            token = get_access_token()
            user_id = token.subject if token else None
            client_id = token.client_id if token else None
            result: Any
            denied_reason: Optional[str] = None
            principal_obj: Optional[Principal] = None

            if token is None or not user_id:
                denied_reason = "unauthenticated"
            else:
                state = await load_user_state(user_id)
                if state is None or not state.is_active:
                    denied_reason = "account inactive"
                else:
                    # Role re-check on every call: a demoted user loses scopes at once.
                    effective = set(token.scopes) & config.allowed_scopes_for_roles(
                        state.roles
                    )
                    if scope not in effective:
                        denied_reason = f"missing scope {scope}"
                    elif admin and not (
                        "admin" in state.roles
                        and config.ADMIN_SCOPE in effective
                        and config.admin_tools_enabled()
                    ):
                        denied_reason = "admin role, admin scope and admin tools enabled required"
                    else:
                        principal_obj = Principal(
                            user_id=state.user_id,
                            username=state.username,
                            roles=state.roles,
                            scopes=sorted(effective),
                            client_id=token.client_id,
                            client_name=await _client_name(token.client_id),
                        )

            error: Optional[str] = None
            if principal_obj is None:
                result = error_result(
                    "forbidden" if denied_reason != "unauthenticated" else "unauthenticated",
                    f"Not allowed: {denied_reason}",
                )
                error = f"forbidden: {denied_reason}"
            else:
                ctx_token = _current.set(principal_obj)
                try:
                    result = await fn(*args, **kwargs)
                except ToolError as exc:
                    result = error_result(exc.code, exc.message)
                    error = f"{exc.code}: {exc.message}"
                except Exception as exc:
                    logger.exception("mcp tool %s failed", tool_name)
                    result = error_result("internal_error", "The tool failed unexpectedly")
                    error = f"internal_error: {type(exc).__name__}"
                finally:
                    _current.reset(ctx_token)

            if error is None and isinstance(result, dict) and "error" in result:
                err = result["error"]
                error = (
                    f"{err.get('code')}: {err.get('message')}"
                    if isinstance(err, dict)
                    else str(err)
                )
            duration_ms = int((time.monotonic() - started) * 1000)
            chat_id = kwargs.get("chat_id") or (
                result.get("chat_id") if isinstance(result, dict) else None
            )
            await write_audit(
                user_id=user_id,
                client_id=client_id,
                tool=tool_name,
                scope=scope,
                args=kwargs,
                ok=error is None,
                error=error,
                chat_id=chat_id if isinstance(chat_id, str) else None,
                duration_ms=duration_ms,
            )
            logger.info(
                "mcp tool=%s user=%s client=%s ok=%s ms=%d%s",
                tool_name,
                user_id,
                client_id,
                error is None,
                duration_ms,
                f" error={error}" if error else "",
            )
            return result

        _REGISTRY.append(
            ToolSpec(
                fn=wrapper,
                name=tool_name,
                title=title,
                description=description,
                scope=scope,
                admin=admin,
                annotations=ToolAnnotations(
                    title=title,
                    readOnlyHint=read_only,
                    destructiveHint=destructive,
                    idempotentHint=idempotent,
                    openWorldHint=open_world,
                ),
            )
        )
        return wrapper

    return decorator
