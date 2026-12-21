"""App-only MCP App tools through a real FastMCP ``tools/call`` (issue #1841).

An MCP App view reaches ``cao_fetch_history``, ``subscribe_events`` and
``submit_command`` through its host, which proxies the view's call to the server
as an ordinary ``tools/call``. The other tests of these tools call the ``_impl``
functions directly, so a middleware that refused the call was never exercised.
These tests drive an in-process ``fastmcp.Client`` against a real ``FastMCP``
server, with the cao-server HTTP hop mocked.
"""

from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from cli_agent_orchestrator.mcp_server import app_tools
from cli_agent_orchestrator.mcp_server import server as cao_server

APP_ONLY_TOOLS = ("cao_fetch_history", "subscribe_events", "submit_command")


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> FastMCP:
    """A real FastMCP server with the MCP Apps tools registered."""

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CAO_MCP_APPS_ENABLED", "true")
    monkeypatch.delenv("CAO_TERMINAL_ID", raising=False)
    mcp = FastMCP("app-only-call-check")
    assert app_tools.register_app_tools(mcp) is True
    return mcp


def _response(payload: Any) -> MagicMock:
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = payload
    return resp


@pytest.mark.asyncio
async def test_tools_list_omits_every_app_only_tool(server: FastMCP) -> None:
    """Hiding from ``tools/list`` is kept: the model must not see app-only tools."""

    async with Client(server) as client:
        listed = {tool.name for tool in await client.list_tools()}

    assert listed.isdisjoint(APP_ONLY_TOOLS)
    # The model-visible MCP App tools are still listed.
    assert {"render_dashboard", "render_agent_view", "render_graph_view"} <= listed


@pytest.mark.asyncio
async def test_tools_call_cao_fetch_history_succeeds(server: FastMCP) -> None:
    """A view's ``cao_fetch_history`` call reaches cao-server and returns its events."""

    events: List[Dict[str, Any]] = [
        {
            "id": "ev-1",
            "kind": "completion",
            "terminal_id": "abcd1234",
            "session_name": "cao-foo",
            "timestamp": "2026-12-17T00:00:01+00:00",
            "detail": {},
        }
    ]
    calls: List[str] = []

    def _fake_get(url: str, params=None, headers=None, timeout=None):
        calls.append(url)
        return _response({"events": events})

    with patch.object(app_tools.requests, "get", _fake_get):
        async with Client(server) as client:
            result = await client.call_tool("cao_fetch_history", {"limit": 5})

    assert calls and calls[0].endswith("/events/history")
    assert [event["id"] for event in result.data["events"]] == ["ev-1"]


@pytest.mark.asyncio
async def test_tools_call_subscribe_events_succeeds(server: FastMCP) -> None:
    """A view's ``subscribe_events`` call returns the stream descriptor."""

    async with Client(server) as client:
        result = await client.call_tool("subscribe_events", {})

    assert result.data["sse_url"] == "/events"
    assert result.data["history_tool"] == "cao_fetch_history"


@pytest.mark.asyncio
async def test_tools_call_submit_command_succeeds(server: FastMCP) -> None:
    """A view's command button reaches the routed endpoint when the scope allows it."""

    posted: List[Dict[str, Any]] = []

    def _fake_post(url: str, params=None, headers=None, timeout=None, **kwargs: Any):
        posted.append({"url": url, "params": params})
        return _response({"ok": True})

    with (
        patch.object(app_tools, "get_scopes_for_local_token", return_value=["cao:write"]),
        patch.object(app_tools.requests, "post", _fake_post),
    ):
        async with Client(server) as client:
            result = await client.call_tool(
                "submit_command", {"kind": "interrupt", "payload": {"terminal_id": "abcd1234"}}
            )

    assert result.data["success"] is True
    assert posted and posted[0]["url"].endswith("/terminals/abcd1234/key")


@pytest.mark.asyncio
async def test_submit_command_scope_guard_holds_through_tools_call(server: FastMCP) -> None:
    """Making the tool reachable must not weaken the scope pre-check on that path."""

    def _boom(*args: Any, **kwargs: Any):  # pragma: no cover - must not run
        raise AssertionError("a command without the required scope reached routing")

    with (
        patch.object(app_tools, "get_scopes_for_local_token", return_value=["cao:read"]),
        patch.object(app_tools.requests, "post", _boom),
        patch.object(app_tools.requests, "delete", _boom),
    ):
        async with Client(server) as client:
            standard = await client.call_tool(
                "submit_command", {"kind": "interrupt", "payload": {"terminal_id": "abcd1234"}}
            )
            destructive = await client.call_tool(
                "submit_command",
                {"kind": "shutdown_session", "payload": {"session_name": "cao-foo"}},
            )

    assert standard.data == {"success": False, "error": "scope cao:write required"}
    assert destructive.data == {"success": False, "error": "scope cao:admin required"}


# ---------------------------------------------------------------------------
# The same tools behind the allowlist gate, as ``mcp_server/server.py`` mounts
# them: ``register_app_tools`` first, ``_install_allowlist_middleware`` last.


def _gated_server(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> FastMCP:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CAO_MCP_APPS_ENABLED", "true")
    mcp = FastMCP("app-only-gated-check")
    assert app_tools.register_app_tools(mcp) is True
    cao_server._install_allowlist_middleware(mcp)
    return mcp


def _bound_context(allowed_tools: List[str]) -> Dict[str, Any]:
    return {
        "terminal_id": "a1b2c3d4",
        "session_name": "cao-session",
        "provider": "codex",
        "agent_profile": "worker",
        "allowed_tools": allowed_tools,
    }


def _never(*args: Any, **kwargs: Any):  # pragma: no cover - must not run
    raise AssertionError("submit_command reached cao-server for a bound terminal")


@pytest.mark.asyncio
async def test_unbound_caller_reaches_all_three_through_the_gated_server(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """The operator's MCP host (no CAO_TERMINAL_ID) is where views run: #1841 stays fixed."""

    mcp = _gated_server(monkeypatch, tmp_path)
    monkeypatch.delenv("CAO_TERMINAL_ID", raising=False)
    posted: List[str] = []

    def _fake_post(url: str, params=None, headers=None, timeout=None, **kwargs: Any):
        posted.append(url)
        return _response({"ok": True})

    with (
        patch.object(app_tools.requests, "get", lambda *a, **k: _response({"events": []})),
        patch.object(app_tools.requests, "post", _fake_post),
    ):
        async with Client(mcp) as client:
            listed = {tool.name for tool in await client.list_tools()}
            history = await client.call_tool("cao_fetch_history", {"limit": 5})
            stream = await client.call_tool("subscribe_events", {})
            command = await client.call_tool(
                "submit_command", {"kind": "interrupt", "payload": {"terminal_id": "abcd1234"}}
            )

    assert listed.isdisjoint(APP_ONLY_TOOLS)
    assert history.data == {"events": []}
    assert stream.data["sse_url"] == "/events"
    assert command.data["success"] is True
    assert posted and posted[0].endswith("/terminals/abcd1234/key")


@pytest.mark.asyncio
async def test_bound_terminal_without_the_grant_is_refused_by_the_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """A terminal whose allowlist omits ``@cao-mcp-server`` is refused every app-only tool."""

    mcp = _gated_server(monkeypatch, tmp_path)
    monkeypatch.setenv("CAO_TERMINAL_ID", "a1b2c3d4")
    with (
        patch.object(
            cao_server, "_get_terminal_context_from_env", return_value=_bound_context(["fs_read"])
        ),
        patch.object(app_tools.requests, "get", _never),
        patch.object(app_tools.requests, "post", _never),
        patch.object(app_tools.requests, "delete", _never),
    ):
        async with Client(mcp) as client:
            for name in APP_ONLY_TOOLS:
                with pytest.raises(
                    ToolError,
                    match="is not permitted: the calling terminal's allowed tools do not include",
                ):
                    await client.call_tool(name, {"kind": "interrupt"} if "submit" in name else {})


@pytest.mark.asyncio
@pytest.mark.parametrize("grant", [["@cao-mcp-server"], ["*"]])
async def test_bound_terminal_with_the_grant_is_refused_submit_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, grant: List[str]
) -> None:
    """The allowlist gate passes a granted terminal, so ``submit_command`` must refuse it itself.

    ``submit_command`` sends no ``caller_id`` and runs no target-binding check, and
    its scope pre-check is the full set with auth off, so for a bound terminal it
    would reach past the delegation ceiling (create_session with ``allowed_tools=*``,
    assign or interrupt any terminal, shutdown any session).
    """

    mcp = _gated_server(monkeypatch, tmp_path)
    monkeypatch.setenv("CAO_TERMINAL_ID", "a1b2c3d4")
    commands = [
        ("create_session", {"agent_profile": "developer", "allowed_tools": "*"}),
        ("assign", {"terminal_id": "abcd1234", "message": "x"}),
        ("interrupt", {"terminal_id": "abcd1234"}),
        ("shutdown_session", {"session_name": "cao-foo"}),
    ]
    with (
        patch.object(
            cao_server, "_get_terminal_context_from_env", return_value=_bound_context(grant)
        ),
        patch.object(app_tools.requests, "post", _never),
        patch.object(app_tools.requests, "delete", _never),
    ):
        async with Client(mcp) as client:
            results = [
                await client.call_tool("submit_command", {"kind": kind, "payload": payload})
                for kind, payload in commands
            ]

    for result in results:
        assert result.data["success"] is False
        assert "CAO terminal" in result.data["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("grant", [["@cao-mcp-server"], ["*"]])
async def test_bound_terminal_with_the_grant_can_still_call_the_read_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, grant: List[str]
) -> None:
    """``cao_fetch_history`` and ``subscribe_events`` only read, so they stay callable."""

    mcp = _gated_server(monkeypatch, tmp_path)
    monkeypatch.setenv("CAO_TERMINAL_ID", "a1b2c3d4")
    with (
        patch.object(
            cao_server, "_get_terminal_context_from_env", return_value=_bound_context(grant)
        ),
        patch.object(app_tools.requests, "get", lambda *a, **k: _response({"events": []})),
    ):
        async with Client(mcp) as client:
            history = await client.call_tool("cao_fetch_history", {"limit": 5})
            stream = await client.call_tool("subscribe_events", {})

    assert history.data == {"events": []}
    assert stream.data["sse_url"] == "/events"
