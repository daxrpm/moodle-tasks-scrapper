import io

import pytest

from moodle_tasks import client as client_module
from moodle_tasks.broker.gateway import SubmissionWriter, WRITE_FUNCTIONS
from moodle_tasks.broker.gateway import ReadOnlyMoodle
from moodle_tasks.client import MoodleError, encode_multipart
from tests.conftest import BASE


class Response(io.BytesIO):
    def __init__(self, body: bytes):
        super().__init__(body)
        self.headers = {}


def test_multipart_carries_fields_and_files():
    body, ctype = encode_multipart({"token": "t"}, [("file_1", 'a"b.pdf', b"%PDF")])
    boundary = ctype.split("boundary=")[1].encode()
    assert ctype.startswith("multipart/form-data; boundary=")
    assert b'name="token"\r\n\r\nt\r\n' in body
    assert b'filename="a_b.pdf"' in body and b"%PDF" in body
    assert body.endswith(b"--" + boundary + b"--\r\n")


def test_upload_returns_the_draft_id_and_keeps_the_token_in_the_body(tmp_path, monkeypatch):
    seen = []

    def fake(request, timeout=60):
        seen.append(request)
        return Response(b'[{"itemid": 555, "filename": "a.pdf"}]')

    monkeypatch.setattr(client_module, "_open", fake)
    (tmp_path / "a.pdf").write_bytes(b"%PDF-A")
    (tmp_path / "b.zip").write_bytes(b"PK-B")
    item = SubmissionWriter(BASE, "fake-token").upload_files([tmp_path / "a.pdf", tmp_path / "b.zip"])
    request = seen[0]
    assert item == 555 and request.full_url == f"{BASE}/webservice/upload.php"
    assert b"fake-token" in request.data and b"fake-token" not in request.full_url.encode()
    assert b"%PDF-A" in request.data and b"PK-B" in request.data


@pytest.mark.parametrize("body", [
    b'{"error": "Invalid token", "errorcode": "invalidtoken"}', b"[]", b"no es json",
])
def test_upload_failures_are_moodle_errors(tmp_path, monkeypatch, body):
    monkeypatch.setattr(client_module, "_open", lambda request, timeout=60: Response(body))
    (tmp_path / "a.pdf").write_bytes(b"x")
    with pytest.raises(MoodleError):
        SubmissionWriter(BASE, "fake-token").upload_files([tmp_path / "a.pdf"])


def test_only_the_two_submission_functions_can_be_written(site):
    assert WRITE_FUNCTIONS == {"mod_assign_save_submission", "mod_assign_submit_for_grading"}
    site.responses["mod_assign_save_submission"] = []
    writer = SubmissionWriter(BASE, "fake-token")
    assert writer.write("mod_assign_save_submission", assignmentid=1, plugindata={}) == []
    with pytest.raises(MoodleError, match="no permitida"):
        writer.write("core_user_update_users", users=[])
    with pytest.raises(MoodleError, match="no permitida"):
        ReadOnlyMoodle(BASE, "fake-token").call("mod_assign_save_submission", assignmentid=1)
    assert [name for name, _ in site.calls] == ["mod_assign_save_submission"]
