"""What the sync needs from Super Productivity, over its MCP server."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .activities import Activity
from .mcp_client import ToolFailure


class SpUnavailable(RuntimeError):
    """Nextcloud unreachable or busy: stop writing and try next run."""


class TaskGone(RuntimeError):
    """The task was deleted or archived in Super Productivity."""


@dataclass(frozen=True)
class SpProject:
    id: str
    title: str
    folder: str | None


def marker(uid: str) -> str:
    return f"ID Moodle: {uid}"


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def build_notes(a: Activity, tz: ZoneInfo) -> str:
    lines: list[str] = []
    if a.description:
        lines += [a.description, ""]
    lines += ["---", f"Materia: {a.course}"]
    if a.opens:
        lines.append(f"Abre: {datetime.fromtimestamp(a.opens, tz).strftime('%Y-%m-%d %H:%M')}")
    lines += [f"Enlace: {a.url}", marker(a.uid)]
    return "\n".join(lines)


class SuperProductivity:
    def __init__(self, session: Any):
        self._session = session

    def _call(self, tool: str, **arguments: Any) -> Any:
        try:
            return self._session.call(tool, **arguments)
        except ToolFailure as e:
            if e.retryable:
                raise SpUnavailable(str(e)) from e
            raise

    def _task_call(self, tool: str, **arguments: Any) -> Any:
        try:
            return self._call(tool, **arguments)
        except ToolFailure as e:
            if e.code == "NOT_FOUND":
                raise TaskGone(arguments.get("taskId", "")) from e
            raise

    def projects(self) -> list[SpProject]:
        return [SpProject(p["id"], p["title"], p.get("folder"))
                for p in self._call("sp_list_projects")]

    def create_project(self, title: str, folder: str) -> SpProject:
        p = self._call("sp_create_project", title=title, folder=folder)["project"]
        return SpProject(p["id"], p["title"], p.get("folder"))

    def find_task(self, uid: str) -> str | None:
        found = self._call("sp_list_tasks", search=marker(uid), status="any",
                           includeSubTasks=True, limit=50)
        for task in found.get("tasks", []):
            if marker(uid) in (task.get("notes") or "").splitlines():
                return task["id"]
        return None

    def create_task(self, title: str, project_id: str, notes: str,
                    deadline: int | None) -> str:
        args: dict[str, Any] = {"title": title, "projectId": project_id, "notes": notes}
        if deadline is not None:
            args["deadlineAt"] = iso(deadline)
        return self._call("sp_create_task", **args)["task"]["id"]

    def set_deadline(self, task_id: str, deadline: int | None) -> None:
        if deadline is None:
            self._task_call("sp_set_deadline", taskId=task_id, clear=True)
        else:
            self._task_call("sp_set_deadline", taskId=task_id, deadlineAt=iso(deadline))

    def set_done(self, task_id: str, done: bool) -> None:
        self._task_call("sp_complete_task", taskId=task_id, isDone=done)


class DryRunSP:
    """Same interface; describes what would happen and touches nothing."""

    def __init__(self) -> None:
        self.actions: list[str] = []

    def projects(self) -> list[SpProject]:
        return []

    def create_project(self, title: str, folder: str) -> SpProject:
        self.actions.append(f"crear proyecto {title!r} en la carpeta {folder!r}")
        return SpProject(f"dry-p{len(self.actions)}", title, folder)

    def find_task(self, uid: str) -> str | None:
        return None

    def create_task(self, title: str, project_id: str, notes: str,
                    deadline: int | None) -> str:
        when = iso(deadline) if deadline is not None else "sin fecha límite"
        self.actions.append(f"crear tarea {title!r} ({when})")
        return f"dry-t{len(self.actions)}"

    def set_deadline(self, task_id: str, deadline: int | None) -> None:
        self.actions.append(f"fecha límite de {task_id}: {deadline}")

    def set_done(self, task_id: str, done: bool) -> None:
        self.actions.append(f"{'completar' if done else 'reabrir'} {task_id}")
