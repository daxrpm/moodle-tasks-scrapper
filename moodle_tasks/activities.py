"""Assignments and quizzes with their real deadline and submission state.

Rule that shapes this module: when Moodle does not say, the answer is
"unknown" (``None``), never "done".
"""
from __future__ import annotations

from dataclasses import dataclass

from .client import Moodle, MoodleError
from .text import clip, html_to_text

DAY = 86400
ENDED_COURSE_GRACE = 30 * DAY
ATTEMPT_FUNCTIONS = ("mod_quiz_get_user_quiz_attempts", "mod_quiz_get_user_attempts")
DEADLINE_EVENTS = {("assign", "due"), ("quiz", "close")}


@dataclass(frozen=True)
class Activity:
    uid: str
    kind: str
    instance: int
    cmid: int
    course_id: int
    course: str
    course_end: int
    title: str
    description: str
    url: str
    opens: int | None
    deadline: int | None
    submittable: bool
    submitted: bool | None
    status: str


@dataclass(frozen=True)
class Snapshot:
    activities: list[Activity]
    errors: list[str]
    courses_read: list[int]


def _has_grade(feedback: dict | None) -> bool:
    """Moodle keeps grade records with -1 for "not graded yet"."""
    value = ((feedback or {}).get("grade") or {}).get("grade")
    try:
        return float(value) >= 0
    except (TypeError, ValueError):
        return False


def assignment_state(status: dict, offline: bool) -> tuple[bool, str]:
    """(submitted, human status) from ``mod_assign_get_submission_status``."""
    attempt = status.get("lastattempt") or {}
    submission = attempt.get("teamsubmission") or attempt.get("submission") or {}
    state = submission.get("status", "")
    if state == "reopened":
        return False, "reabierta"
    if attempt.get("gradingstatus") == "graded" or _has_grade(status.get("feedback")):
        return True, "calificada"
    if state == "submitted" and not offline:
        return True, "enviada"
    return False, "borrador" if state == "draft" else "sin entregar"


def quiz_finished(m: Moodle, quiz_id: int) -> bool | None:
    """True with a finished attempt; None if the site offers no way to ask."""
    for name in ATTEMPT_FUNCTIONS:
        if m.has_function(name):
            res = m.call(name, quizid=quiz_id, status="finished")
            return any(a.get("state") == "finished" for a in res.get("attempts", []))
    return None


def is_open(a: Activity, now: int) -> bool:
    """False while the opening date is still in the future. What enters the task
    list is ``is_pending(a, now) and is_open(a, now)``."""
    return a.opens is None or a.opens <= now


def _current(a: Activity, now: int) -> bool:
    """Not submitted, and recent enough or still inside its course."""
    if a.submitted is True:
        return False
    if a.deadline is None:
        return a.course_end == 0 or a.course_end > now
    return a.deadline >= now - 7 * DAY


def is_pending(a: Activity, now: int) -> bool:
    return a.submittable and _current(a, now)


def enters_task(a: Activity, now: int) -> bool:
    """Goes into the task list: open, not submitted. Work with no online
    submission goes in too, but never gets reminders."""
    return is_open(a, now) and _current(a, now)


def _calendar_deadlines(events: list[dict], userid: int) -> dict[tuple[str, int], int]:
    """Deadline per activity: a user override beats a group one, which beats the course."""
    best: dict[tuple[str, int], tuple[int, int]] = {}
    for e in events:
        kind = e.get("modulename")
        if (kind, e.get("eventtype")) not in DEADLINE_EVENTS or not e.get("instance"):
            continue
        rank = 2 if e.get("userid") == userid else 1 if e.get("groupid") else 0
        key = (kind, int(e["instance"]))
        candidate = (rank, int(e["timestart"]))
        if key not in best or candidate > best[key]:
            best[key] = candidate
    return {key: value[1] for key, value in best.items()}


def _url(m: Moodle, kind: str, cmid: int) -> str:
    return f"{m.base_url}/mod/{kind}/view.php?id={cmid}"


def _assignment(m, course, a, calendar, errors) -> Activity:
    offline = bool(a.get("nosubmissions"))
    deadline = calendar.get(("assign", a["id"])) or a.get("duedate") or None
    submitted: bool | None = None
    status = "desconocido"
    try:
        res = m.submission_status(a["id"])
        submitted, status = assignment_state(res, offline)
        deadline = (res.get("lastattempt") or {}).get("extensionduedate") or deadline
    except MoodleError as e:
        errors.append(f"{course.get('shortname')}: assign-{a['id']}: {e}")
    return Activity(
        uid=f"assign-{a['id']}", kind="assign", instance=a["id"], cmid=a["cmid"],
        course_id=course["id"], course=course.get("fullname", ""),
        course_end=course.get("enddate") or 0, title=a.get("name", "").strip(),
        description=clip(html_to_text(a.get("intro"))), url=_url(m, "assign", a["cmid"]),
        opens=a.get("allowsubmissionsfromdate") or None, deadline=deadline,
        submittable=not offline, submitted=submitted, status=status)


def _quiz(m, course, q, calendar, errors) -> Activity:
    submitted: bool | None = None
    try:
        submitted = quiz_finished(m, q["id"])
    except MoodleError as e:
        errors.append(f"{course.get('shortname')}: quiz-{q['id']}: {e}")
    status = {True: "terminado", False: "sin intento terminado", None: "desconocido"}
    return Activity(
        uid=f"quiz-{q['id']}", kind="quiz", instance=q["id"], cmid=q["coursemodule"],
        course_id=course["id"], course=course.get("fullname", ""),
        course_end=course.get("enddate") or 0, title=q.get("name", "").strip(),
        description=clip(html_to_text(q.get("intro"))),
        url=_url(m, "quiz", q["coursemodule"]), opens=q.get("timeopen") or None,
        deadline=calendar.get(("quiz", q["id"])) or q.get("timeclose") or None,
        submittable=True, submitted=submitted, status=status[submitted])


def _current_courses(m: Moodle, now: int) -> list[dict]:
    return [c for c in m.courses()
            if not c.get("enddate") or c["enddate"] >= now - ENDED_COURSE_GRACE]


def _deadlines(m: Moodle, course_ids: list[int], now: int) -> dict[tuple[str, int], int]:
    events = m.calendar_events(course_ids, now - 30 * DAY, now + 365 * DAY)
    return _calendar_deadlines(events, m.userid)


def fetch_activities(m: Moodle, now: int) -> Snapshot:
    courses = _current_courses(m, now)
    if not courses:
        return Snapshot([], [], [])
    calendar = _deadlines(m, [c["id"] for c in courses], now)
    activities: list[Activity] = []
    errors: list[str] = []
    read: list[int] = []
    for course in courses:
        complete = True
        for fetch, build in ((m.assignments, _assignment), (m.quizzes, _quiz)):
            try:
                items = fetch([course["id"]])
            except MoodleError as e:
                errors.append(f"{course.get('shortname')}: {e}")
                complete = False
                continue
            activities += [build(m, course, item, calendar, errors) for item in items]
        if complete:  # only then may an absent activity be treated as removed
            read.append(course["id"])
    activities.sort(key=lambda a: (a.deadline is None, a.deadline or 0, a.uid))
    return Snapshot(activities, errors, read)


def _parse_uid(uid: str) -> tuple[str, int]:
    kind, _, number = uid.partition("-")
    if kind not in ("assign", "quiz") or not number.isdigit():
        raise ValueError(f"Identificador de actividad no válido: {uid!r}")
    return kind, int(number)


def fetch_activity(m: Moodle, uid: str, now: int) -> Activity | None:
    """One activity: a single listing locates it, then only its course is queried."""
    kind, number = _parse_uid(uid)
    courses = {c["id"]: c for c in _current_courses(m, now)}
    if not courses:
        return None
    listing, build = ((m.assignments, _assignment) if kind == "assign"
                      else (m.quizzes, _quiz))
    item = next((i for i in listing(list(courses)) if i["id"] == number), None)
    if item is None:
        return None
    course_id = item["_course"]["id"] if kind == "assign" else item["course"]
    # A failed status query already shows up as submitted=None.
    return build(m, courses[course_id], item, _deadlines(m, [course_id], now), [])


def activity_status(m: Moodle, uid: str) -> dict:
    kind, number = _parse_uid(uid)
    if kind == "assign":
        submitted, status = assignment_state(m.submission_status(number), False)
    else:
        submitted = quiz_finished(m, number)
        status = {True: "terminado", False: "sin intento terminado", None: "desconocido"}[submitted]
    return {"uid": uid, "submitted": submitted, "status": status}
