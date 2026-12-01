import asyncio
import socket
from typing import Any

import pytest
import uvicorn
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from moodle_tasks.broker.__main__ import build_app
from moodle_tasks.broker.config import load_config
from moodle_tasks.mcp_client import McpSession, ToolFailure, broker_session, parse_result
from tests.conftest import BASE


def result(text="", error=False, structured=None):
    return CallToolResult(content=[TextContent(type="text", text=text)],
                          is_error=error, structured_content=structured)


def test_prefers_structured_content_then_json_text():
    assert parse_result("t", result("{}", structured={"a": 1})) == {"a": 1}
    assert parse_result("t", result('[{"id": "p1"}]')) == [{"id": "p1"}]


def test_json_errors_keep_their_code_and_retry_flag():
    text = '{"error": "busy", "code": "REMOTE_ACCESS_ERROR", "retryable": true}'
    with pytest.raises(ToolFailure) as info:
        parse_result("sp_x", result(text, error=True))
    assert (info.value.code, info.value.retryable, str(info.value)) == (
        "REMOTE_ACCESS_ERROR", True, "sp_x: busy")


def test_plain_text_errors_are_still_failures():
    with pytest.raises(ToolFailure) as info:
        parse_result("moodle_x", result("Error executing tool moodle_x: nope", error=True))
    assert info.value.code == "TOOL_ERROR" and not info.value.retryable


def fake_server():
    server = MCPServer("fake")

    @server.tool()
    def echo(value: int) -> dict[str, Any]:
        return {"value": value}

    @server.tool()
    def boom() -> dict[str, Any]:
        raise ToolError("no")

    return server


def test_session_calls_tools_from_plain_code():
    with McpSession(lambda: Client(fake_server())) as session:
        assert session.call("echo", value=3) == {"value": 3}
        with pytest.raises(ToolFailure):
            session.call("boom")
        assert session.call("echo", value=4) == {"value": 4}


def test_startup_errors_surface_in_the_caller():
    class Broken:
        async def __aenter__(self):
            raise ConnectionError("sin servidor")

        async def __aexit__(self, *args):
            return False

    with pytest.raises(ConnectionError):
        with McpSession(Broken):
            pass


def test_broker_session_over_http_needs_the_right_bearer(site, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    bearer = "b" * 40
    config = load_config({"MOODLE_URL": BASE, "MOODLE_TOKEN": "fake-token",
                          "BROKER_BEARER_TOKEN": bearer, "BROKER_PORT": str(port),
                          "BROKER_OUTBOX": str(tmp_path)})
    url = f"http://127.0.0.1:{port}/mcp"

    async def serve():
        server = uvicorn.Server(uvicorn.Config(
            build_app(config), host="127.0.0.1", port=port, log_level="error"))
        task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
        try:
            def use_it():
                with broker_session(url, bearer, timeout=15) as session:
                    return session.call("moodle_courses")

            def wrong_bearer():
                with broker_session(url, "x" * 40, timeout=15):
                    pass

            loop = asyncio.get_running_loop()
            assert (await loop.run_in_executor(None, use_it))["items"][0]["short"] == "CD"
            with pytest.raises(Exception):
                await loop.run_in_executor(None, wrong_bearer)
        finally:
            server.should_exit = True
            await task

    asyncio.run(serve())


def test_startup_failure_reports_the_child_process_message():
    import tempfile

    log = tempfile.TemporaryFile("w+")

    class Dies:
        async def __aenter__(self):
            log.write("Configuration is invalid.\n  - X: Required\n")
            raise ConnectionError("cerrado")

        async def __aexit__(self, *args):
            return False

    with pytest.raises(ToolFailure, match="Configuration is invalid"):
        with McpSession(Dies, stderr=log):
            pass
