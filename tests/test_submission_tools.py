import asyncio

import pytest
from mcp import Client

from moodle_tasks.broker.__main__ import build_runtime
from moodle_tasks.broker.approvals import Approvals
from moodle_tasks.broker.config import load_config
from moodle_tasks.broker.files import Outbox
from moodle_tasks.broker.gateway import ReadOnlyMoodle, SubmissionWriter
from moodle_tasks.broker.server import build_server
from tests.conftest import BASE, NOW
from tests.test_approvals import FakeBot, World

BEARER = "b" * 40
BOT_TOKEN = "123456789:AAH" + "x" * 32
ENV = {"MOODLE_URL": BASE, "MOODLE_TOKEN": "fake-token", "BROKER_BEARER_TOKEN": BEARER}
SUBMISSION_ENV = {**ENV, "TELEGRAM_BOT_TOKEN": BOT_TOKEN, "TELEGRAM_OWNER_ID": "4242",
                  "BROKER_INBOX": "/tmp/inbox"}


def test_submissions_need_all_three_settings_and_valid_values():
    cfg = load_config(SUBMISSION_ENV)
    assert cfg.submissions_enabled and cfg.owner_id == 4242
    assert BOT_TOKEN not in repr(cfg) and not load_config(ENV).submissions_enabled
    for change in ({"TELEGRAM_BOT_TOKEN": ""}, {"TELEGRAM_OWNER_ID": "abc"},
                   {"TELEGRAM_OWNER_ID": "0"}, {"TELEGRAM_BOT_TOKEN": "no-es-un-token"},
                   {"BROKER_INBOX": ""}):
        with pytest.raises(ValueError):
            load_config({**SUBMISSION_ENV, **change})


def test_the_runtime_has_a_poller_only_with_submissions(tmp_path):
    plain = build_runtime(load_config({**ENV, "BROKER_OUTBOX": str(tmp_path)}))
    full = build_runtime(load_config({**SUBMISSION_ENV, "BROKER_OUTBOX": str(tmp_path / "o"),
                                      "BROKER_INBOX": str(tmp_path / "in"),
                                      "BROKER_STAGING": str(tmp_path / "st")}))
    assert plain.poller is None and full.poller is not None and not full.poller.is_alive()


def make(site, monkeypatch, tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "informe.pdf").write_bytes(b"%PDF")
    world, bot = World(site, monkeypatch), FakeBot()
    approvals = Approvals(moodle=ReadOnlyMoodle(BASE, "fake-token"),
                          writer=SubmissionWriter(BASE, "fake-token"), bot=bot, owner_id=4242,
                          inbox=inbox, staging=tmp_path / "st", clock=lambda: NOW)
    return build_server(ReadOnlyMoodle(BASE, "fake-token"), Outbox(tmp_path / "out"),
                        lambda: NOW, approvals=approvals), world, bot


def call(server, name, args):
    async def run():
        async with Client(server) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            return tools, await client.call_tool(name, args)

    return asyncio.run(run())


def test_the_agent_can_prepare_and_ask_but_there_is_no_approve_tool(site, monkeypatch, tmp_path):
    server, world, bot = make(site, monkeypatch, tmp_path)
    tools, result = call(server, "moodle_prepare_submission",
                         {"uid": "assign-10", "files": ["informe.pdf"]})
    assert {"moodle_prepare_submission", "moodle_submission_request"} <= tools
    assert not [t for t in tools if "approve" in t or "confirm" in t]
    assert result.structured_content["status"] == "pending" and world.saves == []
    request_id = result.structured_content["request_id"]
    _, status = call(server, "moodle_submission_request", {"request_id": request_id})
    assert status.structured_content["status"] == "pending"


def test_prepare_errors_are_clear_and_leak_nothing(site, monkeypatch, tmp_path):
    server, _, _ = make(site, monkeypatch, tmp_path)
    _, result = call(server, "moodle_prepare_submission",
                     {"uid": "quiz-5", "files": ["informe.pdf"]})
    assert result.is_error and "cuestionarios" in result.content[0].text
    _, result = call(server, "moodle_prepare_submission",
                     {"uid": "assign-10", "files": ["../informe.pdf"]})
    assert result.is_error and "no válido" in result.content[0].text


def test_without_approvals_there_are_no_submission_tools(site, tmp_path):
    server = build_server(ReadOnlyMoodle(BASE, "fake-token"), Outbox(tmp_path), lambda: NOW)
    tools, _ = call(server, "moodle_courses", {})
    assert not [t for t in tools if "submission" in t]
