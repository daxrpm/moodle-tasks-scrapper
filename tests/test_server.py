import asyncio
import socket

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from moodle_tasks.broker.__main__ import build_app
from moodle_tasks.broker.config import load_config
from moodle_tasks.broker.files import Outbox
from moodle_tasks.broker.gateway import ReadOnlyMoodle
from moodle_tasks.broker.server import build_server
from tests.conftest import BASE, NOW

BEARER = "b" * 40
ENV = {"MOODLE_URL": BASE, "MOODLE_TOKEN": "fake-token", "BROKER_BEARER_TOKEN": BEARER}
TOOLS = {
    "moodle_activities", "moodle_activity", "moodle_activity_status", "moodle_calendar",
    "moodle_course_contents", "moodle_courses", "moodle_download_file", "moodle_forums",
    "moodle_grades", "moodle_messages", "moodle_pending",
}


def server(tmp_path):
    return build_server(ReadOnlyMoodle(BASE, "fake-token"), Outbox(tmp_path), lambda: NOW)


def call(tmp_path, name, args=None):
    async def run():
        async with Client(server(tmp_path)) as c:
            return await c.call_tool(name, args or {})

    return asyncio.run(run())


def test_exposes_only_read_tools(site, tmp_path):
    async def run():
        async with Client(server(tmp_path)) as c:
            return (await c.list_tools()).tools

    tools = asyncio.run(run())
    assert {t.name for t in tools} == TOOLS
    assert all(t.annotations.read_only_hint for t in tools if t.name != "moodle_download_file")
    assert all(t.description for t in tools)


def test_returns_structured_data(site, tmp_path):
    result = call(tmp_path, "moodle_courses")
    assert result.structured_content["items"][0]["name"] == "Compu Distribuida"


def test_expired_token_says_what_to_do_and_leaks_nothing(site, tmp_path):
    site.responses["core_webservice_get_site_info"] = {
        "exception": "x", "message": "Invalid token fake-token", "errorcode": "invalidtoken"}
    result = call(tmp_path, "moodle_courses")
    text = result.content[0].text
    assert result.is_error and "genera uno nuevo" in text and "fake-token" not in text


def test_moodle_errors_are_redacted(site, tmp_path):
    site.responses["core_course_get_contents"] = {
        "exception": "x", "message": "fallo con fake-token", "errorcode": "boom"}
    text = call(tmp_path, "moodle_course_contents", {"course_id": 1}).content[0].text
    assert "***" in text and "fake-token" not in text


@pytest.mark.parametrize("change", [
    {"MOODLE_URL": "http://moodle.example.edu"}, {"MOODLE_TOKEN": ""},
    {"BROKER_BEARER_TOKEN": "corto"}, {"BROKER_PORT": "80"}, {"BROKER_PORT": "abc"},
])
def test_config_rejects_unsafe_values(change):
    with pytest.raises(ValueError):
        load_config({**ENV, **change})


def test_config_repr_hides_secrets():
    assert "fake-token" not in repr(load_config(ENV)) and BEARER not in repr(load_config(ENV))


def test_http_requires_the_bearer_token(site, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    config = load_config({**ENV, "BROKER_PORT": str(port), "BROKER_OUTBOX": str(tmp_path)})
    url = f"http://127.0.0.1:{port}/mcp"

    async def run():
        srv = uvicorn.Server(uvicorn.Config(
            build_app(config), host="127.0.0.1", port=port, log_level="error"))
        task = asyncio.create_task(srv.serve())
        while not srv.started:
            await asyncio.sleep(0.05)
        try:
            async with httpx2.AsyncClient() as http:
                for headers in ({}, {"Authorization": "Bearer " + "x" * 40}):
                    assert (await http.post(url, json={}, headers=headers)).status_code == 401
            auth = {"Authorization": f"Bearer {BEARER}"}
            async with httpx2.AsyncClient(headers=auth, timeout=10) as http:
                async with Client(streamable_http_client(url, http_client=http)) as c:
                    assert {t.name for t in (await c.list_tools()).tools} == TOOLS
        finally:
            srv.should_exit = True
            await task

    asyncio.run(run())
