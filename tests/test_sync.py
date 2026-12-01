from zoneinfo import ZoneInfo

from moodle_tasks.courses_cfg import CoursesConfig
from moodle_tasks.mcp_client import ToolFailure
from moodle_tasks.sp import SpProject
from moodle_tasks.state import MemoryState
from moodle_tasks.sync import run_sync
from tests.conftest import DAY, NOW
from tests.fakes import FakeSP, ScriptedSession, act

TZ = ZoneInfo("America/Guayaquil")
EPN = SpProject("p-epn", "Data Mining y Machine Learning", "EPN")


def sync(items, sp, state, *, cfg=None, now=NOW, read=(1,), errors=(), pauses=None):
    broker = ScriptedSession(moodle_activities={
        "items": items, "errors": list(errors), "courses_read": list(read)})
    return run_sync(broker=broker, sp=sp, state=state, cfg=cfg or CoursesConfig(), tz=TZ,
                    now=now, pause=(pauses if pauses is not None else []).append)


def record(state, uid="assign-10"):
    return state.snapshot()["activities"][uid]


def test_creates_the_task_with_deadline_notes_and_project():
    sp, state = FakeSP([EPN]), MemoryState()
    report = sync([act()], sp, state)
    assert (report.created, report.errors) == (1, [])
    assert sp.writes == [("create", "Deber 3", "p-epn", NOW + 2 * DAY)]
    assert "ID Moodle: assign-10" in sp.tasks["t1"]["notes"]
    assert record(state)["sp_task_id"] == "t1" and record(state)["deadline"] == NOW + 2 * DAY


def test_a_second_run_changes_nothing():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    before = list(sp.writes)
    report = sync([act()], sp, state)
    assert sp.writes == before and (report.created, report.updated, report.completed) == (0, 0, 0)


def test_creates_the_project_inside_the_folder_and_remembers_it():
    sp, state = FakeSP(), MemoryState()
    sync([act(), act(uid="assign-11", instance=11)], sp, state)
    assert sp.writes[0] == ("project", "Data Mining y Machine Learning", "EPN")
    assert [w[0] for w in sp.writes] == ["project", "create", "create"]
    assert state.snapshot()["projects"]["1"]["id"] == "p1"


def test_configured_title_reuses_an_existing_project_in_the_folder():
    sp = FakeSP([SpProject("p9", "Minería de Datos", "EPN")])
    sync([act()], sp, MemoryState(), cfg=CoursesConfig(projects={1: "minería de datos"}))
    assert sp.writes == [("create", "Deber 3", "p9", NOW + 2 * DAY)]


def test_a_project_with_the_same_name_in_another_folder_is_not_reused():
    sp = FakeSP([SpProject("p-cern", "Data Mining y Machine Learning", "CERN")])
    sync([act()], sp, MemoryState())
    assert sp.writes[0][0] == "project"


def test_waits_for_the_opening_date():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act(opens=NOW + DAY)], sp, state)
    assert sp.writes == [] and state.snapshot()["activities"] == {}
    sync([act(opens=NOW + DAY)], sp, state, now=NOW + DAY + 1)
    assert [w[0] for w in sp.writes] == ["create"]


def test_never_creates_what_is_already_submitted():
    sp = FakeSP([EPN])
    sync([act(submitted=True)], sp, MemoryState())
    assert sp.writes == []


def test_offline_work_enters_the_list():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act(submittable=False)], sp, state)
    assert record(state)["submittable"] is False and len(sp.writes) == 1


def test_deadline_changes_are_pushed_once_and_can_be_cleared():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    sync([act(deadline=NOW + 3 * DAY)], sp, state)
    sync([act(deadline=NOW + 3 * DAY)], sp, state)
    sync([act(deadline=None)], sp, state)
    assert sp.writes[1:] == [("deadline", "t1", NOW + 3 * DAY), ("deadline", "t1", None)]


def test_completes_when_moodle_says_submitted_and_reopens_if_it_undoes_it():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    report = sync([act(submitted=True)], sp, state)
    assert report.completed == 1 and sp.writes[-1] == ("done", "t1", True)
    sync([act(submitted=True)], sp, state)
    assert sp.writes.count(("done", "t1", True)) == 1
    report = sync([act(submitted=False)], sp, state)
    assert report.reopened == 1 and sp.writes[-1] == ("done", "t1", False)


def test_never_reopens_what_the_user_completed_and_ignores_unknown_state():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    sync([act(submitted=False)], sp, state)
    sync([act(submitted=None)], sp, state)
    assert [w[0] for w in sp.writes] == ["create"]


def test_adopts_a_task_that_already_has_the_marker():
    sp, state = FakeSP([EPN]), MemoryState()
    sp.existing["assign-10"] = "t-old"
    report = sync([act()], sp, state)
    assert (report.adopted, report.created) == (1, 0)
    assert sp.writes == [("deadline", "t-old", NOW + 2 * DAY)]
    assert record(state)["sp_task_id"] == "t-old"


def test_a_deleted_task_is_never_recreated():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    sp.gone.add("t1")
    report = sync([act(deadline=NOW + 3 * DAY)], sp, state)
    assert report.errors == [] and record(state)["gone"] is True
    sync([act(deadline=NOW + 4 * DAY)], sp, state)
    assert [w[0] for w in sp.writes] == ["create"]


def test_an_unavailable_server_stops_the_writes_but_keeps_what_reminders_need():
    sp, state = FakeSP([EPN]), MemoryState()
    sp.unavailable = True
    report = sync([act(), act(uid="assign-11", instance=11)], sp, state)
    assert sp.writes == [] and len(report.errors) == 1
    assert record(state)["sp_task_id"] is None and record(state)["deadline"] == NOW + 2 * DAY
    sp.unavailable = False
    assert sync([act(), act(uid="assign-11", instance=11)], sp, state).created == 2


def test_removed_is_only_decided_for_courses_that_were_read():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    sync([], sp, state, read=())
    assert record(state)["removed"] is False
    sync([], sp, state, read=(1,))
    assert record(state)["removed"] is True
    sync([act()], sp, state)
    assert record(state)["removed"] is False


def test_ignored_courses_are_left_alone():
    sp = FakeSP([EPN])
    sync([act()], sp, MemoryState(), cfg=CoursesConfig(ignore=frozenset({1})))
    assert sp.writes == []


def test_one_second_between_writes_but_not_before_the_first():
    pauses: list[float] = []
    sync([act(), act(uid="assign-11", instance=11)], FakeSP(), MemoryState(), pauses=pauses)
    assert pauses == [1.0, 1.0]  # project, task, task


def test_moodle_errors_fail_the_run_without_stopping_it():
    sp = FakeSP([EPN])
    report = sync([act()], sp, MemoryState(), errors=["CD: fallo"])
    assert report.errors == ["CD: fallo"] and report.created == 1


def test_a_tool_failure_on_one_task_does_not_block_the_rest():
    class Picky(FakeSP):
        def create_task(self, title, *args):
            if title == "Malo":
                raise ToolFailure("sp_create_task", "VALIDATION_ERROR", "no")
            return super().create_task(title, *args)

    sp = Picky([EPN])
    report = sync([act(title="Malo"), act(uid="assign-11", instance=11)], sp, MemoryState())
    assert report.created == 1 and len(report.errors) == 1 and "assign-10" in report.errors[0]


def test_a_task_never_created_is_not_created_after_it_gets_submitted():
    sp, state = FakeSP([EPN]), MemoryState()
    sp.unavailable = True
    sync([act()], sp, state)          # recorded, but nothing could be written
    sp.unavailable = False
    report = sync([act(submitted=True)], sp, state)
    assert sp.writes == [] and report.created == 0
