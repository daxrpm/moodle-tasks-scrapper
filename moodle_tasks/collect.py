"""Turn Moodle data into a flat list of tasks."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from urllib.parse import urlparse

from .activities import assignment_state, quiz_finished
from .client import Moodle, MoodleError
from .text import html_to_text

DAY = 86400
IGNORED_EVENT_TYPES = {"open", "gradingdue"}


@dataclass
class Task:
    uid: str
    title: str
    course: str
    course_short: str
    kind: str                 # assign, quiz, forum, user, site, course, ...
    due: int                  # unix timestamp
    url: str
    description: str = ""
    start: int | None = None  # e.g. assignment "allow submissions from"
    completed: bool | None = None  # None = unknown
    status: str = ""          # human readable (submitted, new, overdue, ...)
    raw: dict = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("raw")
        return d


def _key(ev: dict) -> str:
    mod = ev.get("modulename")
    if mod and ev.get("instance"):
        return f"{mod}-{ev['instance']}-{ev.get('eventtype', '')}"
    return f"event-{ev['id']}"


def collect(m: Moodle, days_back: int = 30, days_ahead: int = 180,
            check_submissions: bool = True, log=print) -> list[Task]:
    now = int(time.time())
    host = urlparse(m.base_url).hostname
    t_from, t_to = now - days_back * DAY, now + days_ahead * DAY

    info = m.site_info
    log(f"Usuario: {info.get('fullname')} ({info.get('username')}) - {info.get('sitename')}"
        f" - Moodle {info.get('release')}")

    courses = m.courses()
    by_id = {c["id"]: c for c in courses}
    ids = list(by_id)
    log(f"Cursos matriculados: {len(courses)}")

    # 1. Every dated event in the window (assign due dates, quiz closes, user events...)
    events = m.calendar_events(ids, t_from, t_to)
    log(f"Eventos de calendario: {len(events)}")

    # 2. Pending items from the dashboard timeline (absence proves nothing).
    #    Matched by event id: here "instance" is the course-module id.
    pending: dict[int, dict] = {}
    try:
        for ev in m.action_events(t_from):
            pending[ev["id"]] = ev
        log(f"Pendientes (línea de tiempo): {len(pending)}")
    except MoodleError as e:
        log(f"Aviso: no se pudo leer la línea de tiempo: {e}")

    # 3. Assignments, for real submission state and better descriptions
    assigns: dict[int, dict] = {}
    try:
        for a in m.assignments(ids):
            assigns[a["id"]] = a
    except MoodleError as e:
        log(f"Aviso: mod_assign_get_assignments falló: {e}")

    tasks: dict[str, Task] = {}
    for ev in events:
        k = _key(ev)
        if k in tasks or ev.get("eventtype") in IGNORED_EVENT_TYPES:
            continue
        course = by_id.get(ev.get("courseid")) or {}
        mod = ev.get("modulename") or ""
        kind = mod or ev.get("eventtype", "event")
        url = ev.get("url") or (
            f"{m.base_url}/mod/{mod}/view.php?id={ev['cmid']}" if ev.get("cmid")
            else f"{m.base_url}/calendar/view.php?view=day&time={ev['timestart']}")
        t = Task(
            uid=f"moodle-{k}@{host}",
            title=ev.get("name", "").strip(),
            course=course.get("fullname", ""),
            course_short=course.get("shortname", ""),
            kind=kind,
            due=int(ev["timestart"]) + int(ev.get("timeduration") or 0),
            url=url,
            description=html_to_text(ev.get("description")),
            raw=ev,
        )
        p = pending.get(ev["id"])
        if p is not None:
            t.completed = False
            t.status = "vencida" if p.get("overdue") else "pendiente"
        tasks[k] = t

    # Timeline items that the calendar call did not return
    seen = {ev["id"] for ev in events}
    for event_id, ev in pending.items():
        if event_id not in seen and ev.get("eventtype") not in IGNORED_EVENT_TYPES:
            k = f"event-{event_id}"
            c = ev.get("course") or {}
            tasks[k] = Task(
                uid=f"moodle-{k}@{host}", title=ev.get("name", "").strip(),
                course=c.get("fullname", ""), course_short=c.get("shortname", ""),
                kind=ev.get("modulename") or "event", due=int(ev["timesort"]),
                url=ev.get("url", ""), description=html_to_text(ev.get("description")),
                completed=False, status="vencida" if ev.get("overdue") else "pendiente",
                raw={**ev, "instance": None})  # not an activity id: never query it

    for t in tasks.values():
        instance = t.raw.get("instance")
        if t.kind == "quiz" and check_submissions and instance:
            try:
                done = quiz_finished(m, instance)
            except MoodleError as e:
                log(f"Aviso: no se pudo leer el cuestionario {instance}: {e}")
                continue
            if done is not None:
                t.completed, t.status = done, "completada" if done else "pendiente"
            continue
        a = assigns.get(instance) if t.kind == "assign" else None
        if not a:
            continue
        if a.get("intro") and len(html_to_text(a["intro"])) > len(t.description):
            t.description = html_to_text(a["intro"])
        if a.get("allowsubmissionsfromdate"):
            t.start = int(a["allowsubmissionsfromdate"])
        if not check_submissions:
            continue
        try:
            st = m.submission_status(a["id"])
        except MoodleError as e:
            log(f"Aviso: no se pudo leer la entrega {a['id']}: {e}")
            continue
        t.completed, t.status = assignment_state(st, bool(a.get("nosubmissions")))
        t.due = (st.get("lastattempt") or {}).get("extensionduedate") or t.due
        if not t.completed and t.due < now:
            t.status += " (vencida)"

    return sorted(tasks.values(), key=lambda t: t.due)
