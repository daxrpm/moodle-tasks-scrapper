from zoneinfo import ZoneInfo

import pytest

from moodle_tasks.activities import Activity
from moodle_tasks.mcp_client import ToolFailure
from moodle_tasks.sp import (
    DryRunSP, SpProject, SpUnavailable, SuperProductivity, TaskGone, build_notes, iso, marker,
)
from tests.conftest import NOW
from tests.fakes import ScriptedSession, act

TZ = ZoneInfo("America/Guayaquil")


def test_iso_has_an_explicit_offset():
    assert iso(0) == "1970-01-01T00:00:00+00:00"


def test_notes_follow_the_spec_and_carry_the_marker():
    a = Activity(**act(description="Resolver\nlos ejercicios", opens=1_796_000_000))
    lines = build_notes(a, TZ).splitlines()
    assert lines[:3] == ["Resolver", "los ejercicios", ""]
    assert "---" in lines and f"Materia: {a.course}" in lines
    assert any(line.startswith("Abre: 2026-") for line in lines)
    assert f"Enlace: {a.url}" in lines and lines[-1] == marker("assign-10") == "ID Moodle: assign-10"


def test_notes_without_description_or_opening_date():
    lines = build_notes(Activity(**act(opens=None)), TZ).splitlines()
    assert lines[0] == "---" and not any(line.startswith("Abre") for line in lines)


def make(**responses):
    session = ScriptedSession(**responses)
    return SuperProductivity(session), session


def test_projects_and_folder_creation():
    sp, session = make(
        sp_list_projects=[{"id": "p1", "title": "Compu Distribuida", "folder": "EPN"},
                          {"id": "p2", "title": "Inbox"}],
        sp_create_project={"project": {"id": "p3", "title": "Redes", "folder": "EPN"}})
    assert sp.projects() == [SpProject("p1", "Compu Distribuida", "EPN"),
                             SpProject("p2", "Inbox", None)]
    assert sp.create_project("Redes", "EPN") == SpProject("p3", "Redes", "EPN")
    assert session.calls[-1] == ("sp_create_project", {"title": "Redes", "folder": "EPN"})


def test_find_task_matches_the_marker_line_exactly():
    tasks = [{"id": "t-prefix", "notes": "x\nID Moodle: assign-100"},
             {"id": "t-ok", "notes": "x\nID Moodle: assign-10\n"}]
    sp, session = make(sp_list_tasks={"tasks": tasks})
    assert sp.find_task("assign-10") == "t-ok"
    assert session.calls[0] == ("sp_list_tasks", {
        "search": "ID Moodle: assign-10", "status": "any", "includeSubTasks": True, "limit": 50})
    assert make(sp_list_tasks={"tasks": tasks[:1]})[0].find_task("assign-10") is None


def test_create_task_sends_the_deadline_only_when_there_is_one():
    sp, session = make(sp_create_task={"task": {"id": "t1"}})
    assert sp.create_task("Deber", "p1", "notas", NOW) == "t1"
    assert session.calls[0][1] == {"title": "Deber", "projectId": "p1", "notes": "notas",
                                   "deadlineAt": iso(NOW)}
    sp.create_task("Deber", "p1", "notas", None)
    assert "deadlineAt" not in session.calls[1][1]


def test_set_deadline_and_done():
    sp, session = make(sp_set_deadline={}, sp_complete_task={})
    sp.set_deadline("t1", NOW)
    sp.set_deadline("t1", None)
    sp.set_done("t1", True)
    assert [c for c in session.calls] == [
        ("sp_set_deadline", {"taskId": "t1", "deadlineAt": iso(NOW)}),
        ("sp_set_deadline", {"taskId": "t1", "clear": True}),
        ("sp_complete_task", {"taskId": "t1", "isDone": True}),
    ]


def test_a_missing_task_is_gone_and_a_busy_server_is_unavailable():
    sp, _ = make(sp_set_deadline=ToolFailure("sp_set_deadline", "NOT_FOUND", "x"),
                 sp_complete_task=ToolFailure("sp_complete_task", "REMOTE_ACCESS_ERROR", "x", True),
                 sp_list_projects=ToolFailure("sp_list_projects", "CONCURRENCY_ERROR", "x", True),
                 sp_create_task=ToolFailure("sp_create_task", "VALIDATION_ERROR", "x"))
    with pytest.raises(TaskGone):
        sp.set_deadline("t1", NOW)
    with pytest.raises(SpUnavailable):
        sp.set_done("t1", True)
    with pytest.raises(SpUnavailable):
        sp.projects()
    with pytest.raises(ToolFailure):  # anything else is reported, not hidden
        sp.create_task("T", "p", "n", None)


def test_dry_run_changes_nothing_and_describes_everything():
    sp = DryRunSP()
    project = sp.create_project("Redes", "EPN")
    task = sp.create_task("Deber", project.id, "n", NOW)
    sp.set_deadline(task, None)
    sp.set_done(task, True)
    assert sp.projects() == [] and sp.find_task("assign-10") is None
    assert len(sp.actions) == 4 and "Redes" in sp.actions[0] and "Deber" in sp.actions[1]
