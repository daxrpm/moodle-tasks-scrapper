"""Moodle activities -> Super Productivity tasks.

Idempotent and conservative: it only creates a task, moves its deadline and
ticks or unticks the box it ticked itself. Titles and notes are written once.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

from .activities import Activity, enters_task
from .courses_cfg import CoursesConfig, project_title
from .mcp_client import ToolFailure
from .sp import SpProject, SpUnavailable, TaskGone, build_notes
from .state import State


@dataclass
class Report:
    created: int = 0
    adopted: int = 0
    updated: int = 0
    completed: int = 0
    reopened: int = 0
    errors: list[str] = field(default_factory=list)


def _new_record(a: Activity) -> dict:
    return {"uid": a.uid, "kind": a.kind, "course_id": a.course_id, "sp_task_id": None,
            "project_id": None, "sp_deadline": None, "completed_by_sync": False,
            "gone": False, "removed": False, "reminders": {"deadline": None, "done": []}}


def _refresh(rec: dict, a: Activity) -> None:
    rec.update(title=a.title, course=a.course, url=a.url, opens=a.opens, deadline=a.deadline,
               submittable=a.submittable, submitted=a.submitted, removed=False)


class Syncer:
    def __init__(self, sp: Any, state: State, cfg: CoursesConfig, tz: ZoneInfo, now: int,
                 pause: Callable[[float], None]):
        self.sp, self.state, self.cfg, self.tz, self.now, self._pause = sp, state, cfg, tz, now, pause
        self.report = Report()
        self._projects: list[SpProject] | None = None
        self._wrote = False

    def _gap(self) -> None:
        """One second between writes: Nextcloud has answered HTTP 429 before."""
        if self._wrote:
            self._pause(1.0)
        self._wrote = True

    def _patch(self, uid: str, **fields: Any) -> None:
        with self.state.locked() as st:
            st["activities"][uid].update(fields)

    def _remember(self, course_id: int, project: SpProject) -> str:
        with self.state.locked() as st:
            st["projects"][str(course_id)] = {"id": project.id, "title": project.title}
        return project.id

    def project_for(self, a: Activity) -> str:
        if self._projects is None:
            self._projects = self.sp.projects()
        saved = self.state.snapshot()["projects"].get(str(a.course_id))
        if saved and any(p.id == saved["id"] for p in self._projects):
            return saved["id"]
        title = project_title(self.cfg, a.course_id, a.course)
        for p in self._projects:
            if p.title.casefold() == title.casefold() and \
                    (p.folder or "").casefold() == self.cfg.folder.casefold():
                return self._remember(a.course_id, p)
        self._gap()
        created = self.sp.create_project(title, self.cfg.folder)
        self._projects.append(created)
        return self._remember(a.course_id, created)

    def create_or_adopt(self, a: Activity, rec: dict) -> None:
        project_id = self.project_for(a)
        existing = self.sp.find_task(a.uid)
        if existing:
            self._patch(a.uid, sp_task_id=existing, project_id=project_id,
                        sp_deadline=None, completed_by_sync=False)
            self.report.adopted += 1
            self.update(a, {**rec, "sp_task_id": existing, "sp_deadline": None,
                            "completed_by_sync": False})
            return
        self._gap()
        task_id = self.sp.create_task(a.title or a.uid, project_id,
                                      build_notes(a, self.tz), a.deadline)
        self._patch(a.uid, sp_task_id=task_id, project_id=project_id, sp_deadline=a.deadline)
        self.report.created += 1

    def update(self, a: Activity, rec: dict) -> None:
        task_id = rec["sp_task_id"]
        if rec["sp_deadline"] != a.deadline:
            self._gap()
            self.sp.set_deadline(task_id, a.deadline)
            self._patch(a.uid, sp_deadline=a.deadline)
            self.report.updated += 1
        if a.submitted is True and not rec["completed_by_sync"]:
            self._gap()
            self.sp.set_done(task_id, True)
            self._patch(a.uid, completed_by_sync=True)
            self.report.completed += 1
        elif (a.submitted is False and rec["completed_by_sync"]
              and (a.deadline is None or a.deadline > self.now)):
            self._gap()
            self.sp.set_done(task_id, False)
            self._patch(a.uid, completed_by_sync=False)
            self.report.reopened += 1

    def apply(self, a: Activity, rec: dict) -> bool:
        """Returns False when Super Productivity is unavailable: stop writing."""
        try:
            if rec["sp_task_id"] is None:
                if enters_task(a, self.now):  # may have been submitted since it was recorded
                    self.create_or_adopt(a, rec)
            else:
                self.update(a, rec)
        except SpUnavailable as e:
            self.report.errors.append(f"Super Productivity no disponible: {e}")
            return False
        except TaskGone:
            self._patch(a.uid, gone=True)
        except ToolFailure as e:
            self.report.errors.append(f"{a.uid}: {e}")
        return True


def run_sync(*, broker: Any, sp: Any, state: State, cfg: CoursesConfig, tz: ZoneInfo,
             now: int, pause: Callable[[float], None] = time.sleep,
             log: Callable[[str], None] = lambda s: None) -> Report:
    data = broker.call("moodle_activities")
    acts = {a["uid"]: Activity(**a) for a in data["items"] if a["course_id"] not in cfg.ignore}
    read = set(data.get("courses_read", []))
    syncer = Syncer(sp, state, cfg, tz, now, pause)
    syncer.report.errors += list(data.get("errors", []))

    with state.locked() as st:  # local bookkeeping first: reminders depend on it
        records = st["activities"]
        for uid, a in acts.items():
            if uid in records:
                _refresh(records[uid], a)
            elif enters_task(a, now):
                records[uid] = _new_record(a)
                _refresh(records[uid], a)
        for uid, rec in records.items():
            if uid not in acts and rec["course_id"] in read:
                rec["removed"] = True
        work = {uid: dict(rec) for uid, rec in records.items()
                if not rec["removed"] and not rec["gone"] and uid in acts}

    for uid, rec in work.items():
        log(f"{uid}: {acts[uid].title}")
        if not syncer.apply(acts[uid], rec):
            break
    return syncer.report
