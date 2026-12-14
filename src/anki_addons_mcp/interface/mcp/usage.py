"""One log line per MCP call, to see which tools, resources and prompts are used and by which clients.

The lines name what was called, never its arguments: no user input is logged.
"""
import logging
import time
from collections.abc import Mapping
from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.types import CallToolResult

log = logging.getLogger("anki_addons_mcp.usage")

# The logged methods and the params key that names what was called. Other methods (list calls, ping,
# notifications) are not logged.
_NAME_KEYS: Mapping[str, str | None] = {
    "initialize": None,
    "tools/call": "name",
    "prompts/get": "name",
    "resources/read": "uri",
}
_MAX_UA = 100


def _name(method: str, params: Mapping[str, Any] | None) -> str | None:
    key = _NAME_KEYS[method]
    if key is None or not isinstance(params, Mapping):
        return None
    value = params.get(key)
    if not isinstance(value, str):
        return None
    # A resource URI's query (?snapshot=...) is a parameter, not part of the resource's name
    return value.split("?", 1)[0] if method == "resources/read" else value


def _implementation(name: Any, version: Any) -> str | None:
    if not isinstance(name, str) or not name:
        return None
    return f"{name}/{version}" if isinstance(version, str) and version else name


def _client(ctx: ServerRequestContext[Any, Any]) -> str:
    if ctx.method == "initialize" and isinstance(ctx.params, Mapping):
        info = ctx.params.get("clientInfo")
        if isinstance(info, Mapping) and (client := _implementation(info.get("name"), info.get("version"))):
            return client
    client_params = ctx.session.client_params
    if client_params is not None:
        info = client_params.client_info
        if client := _implementation(info.name, info.version):
            return client
    return "unknown"


def _user_agent(ctx: ServerRequestContext[Any, Any]) -> str | None:
    headers = getattr(ctx.request, "headers", None)
    agent = headers.get("user-agent") if headers is not None else None
    return agent[:_MAX_UA] if isinstance(agent, str) and agent else None


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _line(fields: dict[str, str | None]) -> str:
    parts = []
    for key, value in fields.items():
        if value is None:
            continue
        safe = value.isprintable() and not any(c in value for c in ' "=\\')
        parts.append(f"{key}={value if safe else _quote(value)}")
    return "usage " + " ".join(parts)


def _is_tool_error(result: HandlerResult) -> bool:
    """A tool that raised ToolError still succeeds as a request: its result carries isError."""
    if isinstance(result, CallToolResult):
        return bool(result.is_error)
    # The SDK hands middleware the wire form of the result
    return isinstance(result, Mapping) and result.get("isError") is True


class UsageLogger:
    """Server middleware that logs every initialize, tool call, resource read and prompt get."""

    async def __call__(self, ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
        if ctx.method not in _NAME_KEYS or ctx.request_id is None:
            return await call_next(ctx)
        start = time.perf_counter()
        status = "error"
        try:
            result = await call_next(ctx)
            status = "tool_error" if _is_tool_error(result) else "ok"
            return result
        finally:
            self._log(ctx, status, time.perf_counter() - start)

    @staticmethod
    def _log(ctx: ServerRequestContext[Any, Any], status: str, seconds: float) -> None:
        try:
            log.info(_line({
                "method": ctx.method,
                "name": _name(ctx.method, ctx.params),
                "client": _client(ctx),
                "ua": _user_agent(ctx),
                "status": status,
                "ms": str(round(seconds * 1000)),
            }))
        except Exception:  # usage logging must never fail a request
            log.debug("Could not log usage", exc_info=True)
