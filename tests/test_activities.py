import pytest

from moodle_tasks.activities import (
    activity_status, assignment_state, enters_task, fetch_activities, is_open, is_pending, quiz_finished,
)
from tests.conftest import DAY, NOW

DUE = NOW + 2 * DAY


def assign(**over):
    base = {"id": 10, "cmid": 100, "name": "Deber 3", "duedate": DUE,
            "allowsubmissionsfromdate": 0, "intro": "<p>Hola</p>", "nosubmissions": 0}
    return {**base, **over}


def with_assign(site, a=None, status=None):
    site.responses["mod_assign_get_assignments"] = {
        "courses": [{"id": 1, "assignments": [a or assign()]}]}
    site.responses["mod_assign_get_submission_status"] = (
        status if status is not None else {"lastattempt": {"submission": {"status": "new"}}})


def only(site):
    snapshot = fetch_activities(site.client(), NOW)
    assert len(snapshot.activities) == 1
    return snapshot.activities[0]


@pytest.mark.parametrize("status,offline,expected", [
    ({"lastattempt": {"submission": {"status": "new"}}}, False, False),
    ({"lastattempt": {"submission": {"status": "draft"}}}, False, False),
    ({"lastattempt": {"submission": {"status": "submitted"}}}, False, True),
    ({"lastattempt": {"gradingstatus": "graded"}}, False, True),
    ({"lastattempt": {"submission": {"status": "reopened"}},
      "feedback": {"grade": {"grade": "5"}}}, False, False),
    ({"lastattempt": {"submission": {"status": "new"},
                      "teamsubmission": {"status": "submitted"}}}, False, True),
    ({"lastattempt": {"submission": {"status": "submitted"}}}, True, False),
    ({"feedback": {"grade": {"grade": "8"}}}, True, True),
])
def test_assignment_state(status, offline, expected):
    assert assignment_state(status, offline)[0] is expected


def test_assignment_uses_duedate_and_describes_itself(site):
    with_assign(site)
    a = only(site)
    assert (a.uid, a.deadline, a.submitted, a.submittable) == ("assign-10", DUE, False, True)
    assert a.description == "Hola"
    assert a.url == "https://moodle.example.edu/mod/assign/view.php?id=100"


def test_user_override_event_beats_course_event_and_duedate(site):
    with_assign(site)
    event = {"modulename": "assign", "instance": 10, "eventtype": "due"}
    site.responses["core_calendar_get_calendar_events"] = {"events": [
        {**event, "userid": 7, "timestart": DUE + DAY},
        {**event, "userid": 99, "timestart": DUE + 5 * DAY},
    ]}
    assert only(site).deadline == DUE + DAY


def test_extension_beats_everything(site):
    with_assign(site, status={"lastattempt": {"extensionduedate": DUE + 3 * DAY}})
    assert only(site).deadline == DUE + 3 * DAY


def test_failed_status_is_unknown_not_complete(site):
    with_assign(site, status={"exception": "x", "message": "boom", "errorcode": "nope"})
    snapshot = fetch_activities(site.client(), NOW)
    assert snapshot.activities[0].submitted is None
    assert snapshot.errors and snapshot.courses_read == [1]


def test_failed_course_is_not_marked_as_read(site):
    site.responses["mod_assign_get_assignments"] = {
        "exception": "x", "message": "boom", "errorcode": "nope"}
    snapshot = fetch_activities(site.client(), NOW)
    assert snapshot.courses_read == [] and snapshot.errors


def test_long_finished_courses_are_not_queried(site):
    site.responses["core_enrol_get_users_courses"] = [
        {"id": 2, "fullname": "Vieja", "shortname": "V", "enddate": NOW - 40 * DAY}]
    fetch_activities(site.client(), NOW)
    assert not [c for c, _ in site.calls if c.startswith("mod_")]


def test_quiz_close_event_and_finished_attempt(site):
    site.responses["mod_quiz_get_quizzes_by_courses"] = {"quizzes": [
        {"id": 5, "course": 1, "coursemodule": 50, "name": "Quiz", "timeopen": NOW,
         "timeclose": DUE, "intro": ""}]}
    site.responses["core_calendar_get_calendar_events"] = {"events": [
        {"modulename": "quiz", "instance": 5, "eventtype": "close", "timestart": DUE + 60}]}
    site.responses["mod_quiz_get_user_quiz_attempts"] = {"attempts": [{"state": "finished"}]}
    a = only(site)
    assert (a.uid, a.deadline, a.submitted, a.opens) == ("quiz-5", DUE + 60, True, NOW)


def test_quiz_state_is_unknown_without_an_attempts_function(site):
    site.responses["core_webservice_get_site_info"] = {"userid": 7, "functions": []}
    assert quiz_finished(site.client(), 5) is None


def test_activity_status_for_reminders(site):
    with_assign(site, status={"lastattempt": {"submission": {"status": "submitted"}}})
    assert activity_status(site.client(), "assign-10") == {
        "uid": "assign-10", "submitted": True, "status": "enviada"}


@pytest.mark.parametrize("uid", ["forum-1", "assign-x", "assign", ""])
def test_activity_status_rejects_bad_ids(site, uid):
    with pytest.raises(ValueError):
        activity_status(site.client(), uid)


@pytest.mark.parametrize("offset,submitted,expected", [
    (DAY, False, True), (DAY, True, False), (DAY, None, True),
    (-6 * DAY, False, True), (-8 * DAY, False, False),
])
def test_is_pending(site, offset, submitted, expected):
    from dataclasses import replace
    with_assign(site)
    a = replace(only(site), deadline=NOW + offset, submitted=submitted)
    assert is_pending(a, NOW) is expected


@pytest.mark.parametrize("opens,expected", [
    (None, True), (NOW - DAY, True), (NOW, True), (NOW + 1, False), (NOW + 30 * DAY, False),
])
def test_is_open(site, opens, expected):
    from dataclasses import replace
    with_assign(site)
    assert is_open(replace(only(site), opens=opens), NOW) is expected


@pytest.mark.parametrize("over,expected", [
    ({}, True),
    ({"opens": NOW + DAY}, False),
    ({"submitted": True}, False),
    ({"submitted": None}, True),
    ({"submittable": False}, True),
    ({"deadline": NOW - 8 * DAY}, False),
    ({"deadline": None, "course_end": NOW - 1}, False),
    ({"deadline": None, "course_end": 0}, True),
])
def test_enters_task(site, over, expected):
    from dataclasses import replace
    with_assign(site)
    assert enters_task(replace(only(site), **over), NOW) is expected
