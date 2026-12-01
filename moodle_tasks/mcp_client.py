"""A synchronous face on the MCP SDK's async client.

The client stays open on a thread of its own, so plain blocking code can make
several calls over one connection (one process for stdio servers).
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import IO, Any

import httpx2
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult

Opener = Callable[[], AbstractAsyncContextManager[Client]]


class ToolFailure(RuntimeError):
    def __init__(self, tool: str, code: str, message: str, retryable: bool = False):
        super().__init__(f"{tool}: {message}")
        self.tool, self.code, self.retryable = tool, code, retryable


def parse_result(tool: str, result: CallToolResult) -> Any:
    text = result.content[0].text if result.content and hasattr(result.content[0], "text") else ""
    if result.is_error:
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        raise ToolFailure(tool, body.get("code", "TOOL_ERROR"),
                          body.get("error", text[:300] or "error"), bool(body.get("retryable")))
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(text) if text else None


class McpSession:
    def __init__(self, opener: Opener, timeout: float = 90.0, stderr: IO[str] | None = None):
        self._opener = opener
        self._timeout = timeout
        self._stderr = stderr  # a child process's messages, for startup errors
        self._loop = asyncio.new_event_loop()
        self._ready: Future[None] = Future()
        self._stop: asyncio.Event | None = None
        self._client: Client | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> McpSession:
        self._thread.start()
        try:
            self._ready.result(self._timeout)  # startup failures are raised here
        except BaseException as e:
            self._thread.join(5)
            detail = self._child_message()
            self._close_stderr()
            if detail:
                raise ToolFailure("mcp", "STARTUP", detail) from e
            raise
        return self

    def _close_stderr(self) -> None:
        if self._stderr is not None:
            self._stderr.close()
            self._stderr = None

    def _child_message(self) -> str:
        if self._stderr is None:
            return ""
        self._stderr.flush()
        self._stderr.seek(0)
        lines = [ln.strip() for ln in self._stderr.read().splitlines() if ln.strip()]
        return lines[0][:200] if lines else ""

    def __exit__(self, *exc: object) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(15)
        self._close_stderr()

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._loop.close()  # nothing is left running once the client has closed

    async def _main(self) -> None:
        self._stop = asyncio.Event()
        try:
            async with self._opener() as client:
                self._client = client
                self._ready.set_result(None)
                await self._stop.wait()
        except BaseException as e:  # noqa: BLE001 - handed to the caller below
            if not self._ready.done():
                self._ready.set_exception(e)

    def call(self, tool: str, **arguments: Any) -> Any:
        assert self._client is not None
        future = asyncio.run_coroutine_threadsafe(
            self._client.call_tool(tool, arguments), self._loop)
        try:
            result = future.result(self._timeout)
        except TimeoutError:
            future.cancel()
            raise ToolFailure(tool, "TIMEOUT", f"sin respuesta en {self._timeout:.0f} s",
                              retryable=True) from None
        return parse_result(tool, result)


def broker_session(url: str, bearer: str, timeout: float = 90.0) -> McpSession:
    @asynccontextmanager
    async def opener():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {bearer}"},
                                      timeout=timeout) as http:
            async with Client(streamable_http_client(url, http_client=http),
                              read_timeout_seconds=timeout) as client:
                yield client

    return McpSession(opener, timeout)


def sp_session(dist_main: str, env_file: str, timeout: float = 120.0,
               node: str = "node") -> McpSession:
    params = StdioServerParameters(
        command=node, args=[dist_main],
        env={"PATH": os.environ.get("PATH", ""), "SP_ENV_FILE": env_file,
             "SP_LOG_LEVEL": "silent"})
    errlog = tempfile.TemporaryFile(mode="w+")  # keeps the child's messages out of our stderr
    return McpSession(lambda: Client(stdio_client(params, errlog=errlog),
                                     read_timeout_seconds=timeout), timeout, errlog)
