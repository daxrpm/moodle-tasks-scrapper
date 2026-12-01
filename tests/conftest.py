"""A fake Moodle: tests replace the HTTP call, so the real client code runs."""
from __future__ import annotations

import pytest

from moodle_tasks import client as client_module
from moodle_tasks.client import Moodle

BASE = "https://moodle.example.edu"
NOW = 1_796_000_000
DAY = 86400


class FakeSite:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.responses: dict[str, object] = {
            "core_webservice_get_site_info": {
                "userid": 7,
                "functions": [{"name": "mod_quiz_get_user_quiz_attempts"}],
            },
            "core_enrol_get_users_courses": [
                {"id": 1, "fullname": "Compu Distribuida", "shortname": "CD", "enddate": 0}
            ],
            "core_calendar_get_calendar_events": {"events": []},
            "mod_assign_get_assignments": {"courses": []},
            "mod_quiz_get_quizzes_by_courses": {"quizzes": []},
        }

    def post(self, url, params, timeout=60):
        data = dict(params)
        name = data["wsfunction"]
        self.calls.append((name, data))
        response = self.responses[name]
        return response(data) if callable(response) else response

    def client(self) -> Moodle:
        return Moodle(BASE, "fake-token")


@pytest.fixture
def site(monkeypatch) -> FakeSite:
    fake = FakeSite()
    monkeypatch.setattr(client_module, "_post", fake.post)
    return fake
