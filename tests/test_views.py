import pytest

from moodle_tasks.broker import views
from tests.conftest import DAY, NOW

FILE = {"filename": "a.pdf", "fileurl": "https://moodle.example.edu/pluginfile.php/1/a.pdf",
        "filesize": 3}


def with_assign(site, submitted="new"):
    site.responses["mod_assign_get_assignments"] = {"courses": [{"id": 1, "assignments": [
        {"id": 10, "cmid": 100, "name": "Deber", "duedate": NOW + DAY, "intro": "",
         "introattachments": [FILE]}]}]}
    site.responses["mod_assign_get_submission_status"] = {
        "lastattempt": {"submission": {"status": submitted, "plugins": [
            {"fileareas": [{"files": [FILE]}]}]}},
        "feedback": {"gradefordisplay": "<b>9</b>", "plugins": [
            {"editorfields": [{"text": "<p>Bien</p>"}]}]}}


def test_pending_hides_what_is_already_submitted(site):
    with_assign(site, "submitted")
    assert views.pending(site.client(), NOW)["items"] == []
    assert len(views.activities(site.client(), NOW)["items"]) == 1


def test_activity_detail_includes_files_and_feedback(site):
    with_assign(site)
    detail = views.activity(site.client(), "assign-10", NOW)
    assert detail["attachments"][0]["url"] == FILE["fileurl"]
    assert detail["submitted_files"][0]["filename"] == "a.pdf"
    assert detail["grade"] == "9" and detail["feedback"] == "Bien"


def test_unknown_activity_is_an_error(site):
    with pytest.raises(ValueError):
        views.activity(site.client(), "assign-999", NOW)


def test_course_contents(site):
    site.responses["core_course_get_contents"] = [{"name": "Semana 1", "modules": [
        {"name": "Guía", "modname": "resource", "url": "u", "description": "<p>x</p>",
         "contents": [{**FILE, "type": "file"}]}]}]
    section = views.course_contents(site.client(), 1)["sections"][0]
    assert section["modules"][0]["files"][0]["filename"] == "a.pdf"


@pytest.mark.parametrize("args", [{}, {"course_id": 1, "forum_id": 2}])
def test_forums_needs_exactly_one_selector(site, args):
    with pytest.raises(ValueError):
        views.forums(site.client(), **args)


def test_forum_posts_as_plain_text(site):
    site.responses["mod_forum_get_discussion_posts"] = {"posts": [
        {"subject": "Aviso", "message": "<p>Mañana</p>", "author": {"fullname": "Profe"},
         "timecreated": NOW, "attachments": []}]}
    post = views.forums(site.client(), discussion_id=3)["posts"][0]
    assert (post["author"], post["message"]) == ("Profe", "Mañana")


def test_messages_never_call_a_mark_as_read_function(site):
    site.responses["core_message_get_conversations"] = {"conversations": [
        {"id": 4, "name": "", "members": [{"fullname": "Ana"}], "unreadcount": 1,
         "messages": [{"text": "<p>Hola</p>", "timecreated": NOW}]}]}
    site.responses["message_popup_get_popup_notifications"] = {"notifications": [
        {"subject": "Calificado", "smallmessage": "ok", "timecreated": NOW, "read": False}]}
    result = views.messages(site.client())
    assert result["conversations"][0]["last_message"] == "Hola"
    assert result["notifications"][0]["subject"] == "Calificado"
    assert not [c for c, _ in site.calls if "mark" in c]


def test_grades(site):
    site.responses["gradereport_user_get_grade_items"] = {"usergrades": [{"gradeitems": [
        {"itemname": "Deber", "gradeformatted": "9.00", "grademax": 10, "feedback": ""}]}]}
    assert views.grades(site.client(), 1)["items"][0]["grade"] == "9.00"


def test_activity_detail_only_asks_about_that_activity(site):
    site.responses["core_enrol_get_users_courses"] = [
        {"id": 1, "fullname": "Compu Distribuida", "enddate": 0},
        {"id": 2, "fullname": "Redes", "enddate": 0}]
    site.responses["mod_assign_get_assignments"] = {"courses": [
        {"id": 1, "assignments": [{"id": 11, "cmid": 111, "name": "Otro"},
                                  {"id": 12, "cmid": 112, "name": "Otro más"}]},
        {"id": 2, "assignments": [{"id": 10, "cmid": 100, "name": "Deber"}]}]}
    site.responses["mod_assign_get_submission_status"] = {}
    detail = views.activity(site.client(), "assign-10", NOW)
    assert (detail["title"], detail["course"]) == ("Deber", "Redes")
    asked = {c[1]["assignid"] for c in site.calls if c[0] == "mod_assign_get_submission_status"}
    assert asked == {"10"}
    calendar = [c[1] for c in site.calls if c[0] == "core_calendar_get_calendar_events"]
    assert [v for k, v in calendar[0].items() if k.startswith("events[courseids]")] == ["2"]
    assert not [c for c, _ in site.calls if c.startswith("mod_quiz")]


def test_quiz_detail(site):
    site.responses["mod_quiz_get_quizzes_by_courses"] = {"quizzes": [
        {"id": 5, "course": 1, "coursemodule": 50, "name": "Quiz", "timeclose": NOW + DAY}]}
    site.responses["mod_quiz_get_user_quiz_attempts"] = {"attempts": []}
    detail = views.activity(site.client(), "quiz-5", NOW)
    assert (detail["deadline"], detail["submitted"]) == (NOW + DAY, False)
    assert not [c for c, _ in site.calls if c.startswith("mod_assign")]
