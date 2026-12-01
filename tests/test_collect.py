import time

from moodle_tasks.collect import Task, collect
from moodle_tasks.ics import to_ics

SOON = int(time.time()) + 86400


def event(mod, instance, eventtype, n):
    return {"id": n, "modulename": mod, "instance": instance, "eventtype": eventtype,
            "timestart": SOON, "courseid": 1, "name": f"{mod} {eventtype}"}


def run(site, events, pending=()):
    site.responses["core_calendar_get_calendar_events"] = {"events": events}
    site.responses["core_calendar_get_action_events_by_timesort"] = {"events": list(pending)}
    return collect(site.client(), log=lambda s: None)


def test_absence_from_the_timeline_does_not_mean_completed(site):
    tasks = run(site, [event("forum", 3, "due", 1)])
    assert [t.completed for t in tasks] == [None]


def test_open_and_grading_events_are_not_tasks(site):
    tasks = run(site, [event("quiz", 5, "open", 1), event("assign", 9, "gradingdue", 2)])
    assert tasks == []


def test_quiz_completion_comes_from_attempts(site):
    site.responses["mod_quiz_get_user_quiz_attempts"] = {"attempts": []}
    tasks = run(site, [event("quiz", 5, "close", 1)])
    assert [t.completed for t in tasks] == [False]


def test_vtodo_does_not_schedule_at_the_opening_date():
    task = Task(uid="u@h", title="T", course="C", course_short="C", kind="assign",
                due=SOON, url="https://moodle.example.edu", start=SOON - 3600)
    assert "DTSTART" not in to_ics([task], "todo")
