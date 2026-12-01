import io

import pytest

from moodle_tasks import client as client_module
from moodle_tasks.broker.files import MAX_FILE_BYTES, Outbox, safe_filename
from moodle_tasks.broker.gateway import ReadOnlyMoodle
from moodle_tasks.client import MoodleError
from tests.conftest import BASE

GOOD = f"{BASE}/pluginfile.php/12/mod_assign/intro/Enunciado%20final.pdf"


class Response(io.BytesIO):
    def __init__(self, body=b"%PDF", content_type="application/pdf"):
        super().__init__(body)
        self.headers = {"Content-Type": content_type}


@pytest.fixture
def requests(monkeypatch):
    seen = []

    def fake(request, timeout=60):
        seen.append(request)
        return Response()

    monkeypatch.setattr(client_module, "_open", fake)
    return seen


def test_write_functions_are_refused_before_any_request(site):
    m = ReadOnlyMoodle(BASE, "fake-token")
    with pytest.raises(MoodleError, match="no permitida"):
        m.call("mod_assign_submit_for_grading", assignmentid=1)
    assert site.calls == []


def test_download_sends_the_token_in_the_body_only(tmp_path, requests):
    result = Outbox(tmp_path).fetch(ReadOnlyMoodle(BASE, "fake-token"), GOOD + "?token=other")
    request = requests[0]
    assert request.full_url == (
        f"{BASE}/webservice/pluginfile.php/12/mod_assign/intro/Enunciado%20final.pdf")
    assert request.data == b"token=fake-token"
    assert result["filename"] == "Enunciado final.pdf" and result["size"] == 4
    assert (tmp_path / result["path"]).read_bytes() == b"%PDF"


@pytest.mark.parametrize("url", [
    "https://evil.example/pluginfile.php/1/a.pdf",
    "https://moodle.example.edu.evil.example/pluginfile.php/1/a.pdf",
    "https://x@moodle.example.edu/pluginfile.php/1/a.pdf",
    "http://moodle.example.edu/pluginfile.php/1/a.pdf",
    f"{BASE}/login/index.php",
    f"{BASE}/pluginfile.php/1/../../config.php",
    f"{BASE}/pluginfile.php/1/%2e%2e/config.php",
])
def test_foreign_or_traversing_urls_are_refused(tmp_path, requests, url):
    with pytest.raises(MoodleError):
        Outbox(tmp_path).fetch(ReadOnlyMoodle(BASE, "fake-token"), url)
    assert requests == [] and list(tmp_path.iterdir()) == []


def test_oversized_files_leave_nothing_behind(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "_open",
                        lambda request, timeout=60: Response(b"x" * (MAX_FILE_BYTES + 1)))
    with pytest.raises(MoodleError, match="supera"):
        Outbox(tmp_path).fetch(ReadOnlyMoodle(BASE, "fake-token"), GOOD)
    assert list(tmp_path.iterdir()) == []


def test_moodle_json_errors_are_not_saved_as_files(tmp_path, monkeypatch):
    body = b'{"error":"Invalid token","errorcode":"invalidtoken"}'
    monkeypatch.setattr(client_module, "_open",
                        lambda request, timeout=60: Response(body, "application/json"))
    with pytest.raises(MoodleError, match="Invalid token"):
        Outbox(tmp_path).fetch(ReadOnlyMoodle(BASE, "fake-token"), GOOD)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("raw,clean", [
    ("a/b/../x.pdf", "x.pdf"), ("..oculto", "oculto"), ("", "archivo"),
    ("Práctica 1 (v2).docx", "Práctica 1 (v2).docx"), ("a\nb;rm.sh", "a_b_rm.sh"),
])
def test_safe_filename(raw, clean):
    assert safe_filename(raw) == clean
