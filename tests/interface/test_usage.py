import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from starlette.testclient import TestClient

from anki_addons_mcp.application.services import build_services
from anki_addons_mcp.domain.ports import AddonRepository
from anki_addons_mcp.interface.mcp.server import build_server
from tests.fixtures.dataset import KANJI

USAGE = "anki_addons_mcp.usage"


@pytest.fixture
async def client(repository: AddonRepository) -> AsyncIterator[Client]:
    async with Client(build_server(build_services(repository))) as connected:
        yield connected


def usage_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == USAGE]


def fields(line: str) -> dict[str, str]:
    assert line.startswith("usage ")
    return dict(part.split("=", 1) for part in line.removeprefix("usage ").split(" "))


@pytest.mark.anyio
async def test_logs_tool_call_with_name_client_status_and_duration(client: Client,
                                                                   caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger=USAGE)
    await client.call_tool("search_addons", {"query": "secret user text"})
    [line] = usage_lines(caplog)
    logged = fields(line)
    assert logged["method"] == "tools/call"
    assert logged["name"] == "search_addons"
    assert logged["status"] == "ok"
    assert logged["client"] != "unknown"
    assert int(logged["ms"]) >= 0
    assert "secret" not in line


@pytest.mark.anyio
@pytest.mark.parametrize("tool, arguments", [
    ("get_addon", {"addon_id": 999_999}),  # the tool raises ToolError
    ("no_such_tool", {}),
])
async def test_logs_failed_tool_call_as_tool_error(client: Client, caplog: pytest.LogCaptureFixture, tool: str,
                                                   arguments: dict[str, Any]) -> None:
    caplog.set_level("INFO", logger=USAGE)
    result = await client.call_tool(tool, arguments)
    assert result.is_error
    [line] = usage_lines(caplog)
    assert fields(line)["status"] == "tool_error"
    assert fields(line)["name"] == tool


@pytest.mark.anyio
async def test_logs_resource_read_and_prompt_get_but_not_list_calls(client: Client,
                                                                    caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger=USAGE)
    await client.list_tools()
    await client.list_resources()
    await client.list_prompts()
    await client.read_resource(f"anki-addons://addons/{KANJI}")
    await client.get_prompt("find_addon_for_task", {"task": "secret user text"})
    lines = [fields(line) for line in usage_lines(caplog)]
    assert [(f["method"], f["name"], f["status"]) for f in lines] == [
        ("resources/read", f"anki-addons://addons/{KANJI}", "ok"),
        ("prompts/get", "find_addon_for_task", "ok"),
    ]


@pytest.mark.anyio
async def test_logs_failed_resource_read_as_error(client: Client, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger=USAGE)
    with pytest.raises(MCPError):
        await client.read_resource("anki-addons://addons/999999?snapshot=2026-09-01")
    [line] = usage_lines(caplog)
    assert fields(line)["name"] == "anki-addons://addons/999999"  # without the query
    assert fields(line)["status"] == "error"


def test_logs_client_info_and_user_agent_over_http(repository: AddonRepository,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger=USAGE)
    app = build_server(build_services(repository)).streamable_http_app(json_response=True, stateless_http=True,
                                                                         host="0.0.0.0")
    headers = {"accept": "application/json, text/event-stream", "user-agent": "Test Agent/1.0"}
    with TestClient(app) as http:
        initialize = {"protocolVersion": "2025-06-18", "capabilities": {},
                      "clientInfo": {"name": "test-client", "version": "2.0"}}
        response = http.post("/mcp", headers=headers,
                             json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": initialize})
        assert response.status_code == 200
        call = {"name": "list_snapshots", "arguments": {}}
        response = http.post("/mcp", headers=headers | {"mcp-protocol-version": "2025-06-18"},
                             json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": call})
        assert response.status_code == 200
    # A legacy-protocol request carries no client info, so only the initialize line names the client
    assert [re.sub(r"ms=\d+$", "ms=N", line) for line in usage_lines(caplog)] == [
        'usage method=initialize client=test-client/2.0 ua="Test Agent/1.0" status=ok ms=N',
        'usage method=tools/call name=list_snapshots client=unknown ua="Test Agent/1.0" status=ok ms=N',
    ]
