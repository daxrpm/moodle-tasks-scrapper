"""Failure modes that must degrade to "unknown" or to a clean error."""
import io
import os
import urllib.request

import pytest

from moodle_tasks import client as client_module
from moodle_tasks.activities import assignment_state, fetch_activities
from moodle_tasks.broker.files import Outbox, safe_filename
from moodle_tasks.broker.gateway import ReadOnlyMoodle
from moodle_tasks.client import MoodleError
from tests.conftest import BASE, NOW

URL = f"{BASE}/pluginfile.php/1/a.pdf"


class Response(io.BytesIO):
    def __init__(self, body=b"%PDF", headers=None):
        super().__init__(body)
        self.headers = headers or {}


class Stalled(Response):
    def read(self, *args):
        raise TimeoutError("timed out")


@pytest.mark.parametrize("grade", ["-1.00000", "-1", "", None])
def test_a_grade_record_without_a_grade_is_not_a_submission(grade):
    status = {"lastattempt": {"submission": {"status": "new"}},
              "feedback": {"grade": {"grade": grade}}}
    assert assignment_state(status, False)[0] is False


def test_zero_is_a_real_grade():
    assert assignment_state({"feedback": {"grade": {"grade": "0.00000"}}}, False)[0] is True


@pytest.mark.parametrize("failure", [TimeoutError("t"), ConnectionResetError("r")])
def test_network_failures_become_moodle_errors(monkeypatch, failure):
    def broken(*args, **kwargs):
        raise failure

    monkeypatch.setattr(urllib.request, "urlopen", broken)
    with pytest.raises(MoodleError, match="Sin conexión"):
        ReadOnlyMoodle(BASE, "fake-token").call("core_webservice_get_site_info")


@pytest.mark.parametrize("response", [
    Stalled(), Response(b"%PD", {"Content-Length": "10"}),
])
def test_interrupted_downloads_are_rejected(tmp_path, monkeypatch, response):
    monkeypatch.setattr(client_module, "_open", lambda request, timeout=60: response)
    with pytest.raises(MoodleError):
        Outbox(tmp_path).fetch(ReadOnlyMoodle(BASE, "fake-token"), URL)
    assert list(tmp_path.iterdir()) == []


def test_failed_quizzes_do_not_hide_assignments(site):
    site.responses["mod_assign_get_assignments"] = {"courses": [{"id": 1, "assignments": [
        {"id": 10, "cmid": 100, "name": "Deber", "duedate": NOW + 60}]}]}
    site.responses["mod_assign_get_submission_status"] = {}
    site.responses["mod_quiz_get_quizzes_by_courses"] = {
        "exception": "x", "message": "no", "errorcode": "accessexception"}
    snapshot = fetch_activities(site.client(), NOW)
    assert [a.uid for a in snapshot.activities] == ["assign-10"]
    assert snapshot.courses_read == [] and snapshot.errors


def test_downloads_stay_group_readable_under_a_strict_umask(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "_open", lambda request, timeout=60: Response())
    previous = os.umask(0o077)
    try:
        result = Outbox(tmp_path).fetch(ReadOnlyMoodle(BASE, "fake-token"), URL)
    finally:
        os.umask(previous)
    target = tmp_path / result["path"]
    assert target.parent.stat().st_mode & 0o777 == 0o750
    assert target.stat().st_mode & 0o777 == 0o640


def test_long_accented_names_fit_the_filesystem(tmp_path):
    name = safe_filename("á" * 300 + ".pdf")
    assert len(name.encode()) <= 200 and name.endswith(".pdf")
    (tmp_path / name).touch()
