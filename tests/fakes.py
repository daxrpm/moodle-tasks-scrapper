"""In-memory stand-ins used by the sync and reminder tests."""
from __future__ import annotations

from typing import Any

from moodle_tasks.sp import SpProject, SpUnavailable, TaskGone
from tests.conftest import DAY, NOW


class ScriptedSession:
    def __init__(self, **responses: Any):
        self.responses = responses
        self.calls: list[tuple[str, dict]] = []

    def call(self, tool: str, **arguments: Any) -> Any:
        self.calls.append((tool, arguments))
        response = self.responses[tool]
        if isinstance(response, Exception):
            raise response
        return response(arguments) if callable(response) else response


def act(**over: Any) -> dict:
    base = dict(
        uid="assign-10", kind="assign", instance=10, cmid=100, course_id=1,
        course="DATA MINING Y MACHINE LEARNING (ICCD623) GR1CC_2026-2", course_end=0,
        title="Deber 3", description="", url="https://moodle.example.edu/mod/assign/view.php?id=100",
        opens=NOW - DAY, deadline=NOW + 2 * DAY, submittable=True, submitted=False,
        status="sin entregar")
    return {**base, **over}


class FakeSP:
    """Records every write; can be told to fail the way the real MCP does."""

    def __init__(self, projects: list[SpProject] | None = None):
        self._projects = list(projects or [])
        self.tasks: dict[str, dict] = {}
        self.writes: list[tuple] = []
        self.existing: dict[str, str] = {}  # uid -> task id found by find_task
        self.gone: set[str] = set()
        self.unavailable = False
        self._n = 0

    def _guard(self) -> None:
        if self.unavailable:
            raise SpUnavailable("Nextcloud no responde")

    def projects(self) -> list[SpProject]:
        self._guard()
        return list(self._projects)

    def create_project(self, title: str, folder: str) -> SpProject:
        self._guard()
        self._n += 1
        project = SpProject(f"p{self._n}", title, folder)
        self._projects.append(project)
        self.writes.append(("project", title, folder))
        return project

    def find_task(self, uid: str) -> str | None:
        self._guard()
        return self.existing.get(uid)

    def create_task(self, title: str, project_id: str, notes: str, deadline: int | None) -> str:
        self._guard()
        self._n += 1
        task_id = f"t{self._n}"
        self.tasks[task_id] = {"title": title, "project": project_id, "notes": notes}
        self.writes.append(("create", title, project_id, deadline))
        return task_id

    def set_deadline(self, task_id: str, deadline: int | None) -> None:
        self._guard()
        if task_id in self.gone:
            raise TaskGone(task_id)
        self.writes.append(("deadline", task_id, deadline))

    def set_done(self, task_id: str, done: bool) -> None:
        self._guard()
        if task_id in self.gone:
            raise TaskGone(task_id)
        self.writes.append(("done", task_id, done))
