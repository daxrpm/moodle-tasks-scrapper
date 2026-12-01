import io
from zoneinfo import ZoneInfo

import pytest

from moodle_tasks import client as client_module
from moodle_tasks.broker.approvals import Approvals
from moodle_tasks.broker.gateway import ReadOnlyMoodle, SubmissionWriter
from moodle_tasks.broker.telegram import Callback, TelegramError
from tests.conftest import BASE, DAY, NOW

OWNER = 4242


def cfg(plugin, name, value, subtype="assignsubmission"):
    return {"subtype": subtype, "plugin": plugin, "name": name, "value": value}


ASSIGN = {
    "id": 10, "cmid": 100, "name": "Deber 3", "duedate": NOW + DAY, "intro": "",
    "allowsubmissionsfromdate": 0, "nosubmissions": 0, "submissiondrafts": 1,
    "requiresubmissionstatement": 1, "submissionstatement": "Es trabajo propio",
    "cutoffdate": 0, "teamsubmission": 0,
    "configs": [cfg("file", "enabled", "1"), cfg("file", "maxfilesubmissions", "3"),
                cfg("file", "maxsubmissionsizebytes", "1000000"),
                cfg("file", "filetypeslist", ".pdf,.zip"), cfg("onlinetext", "enabled", "0")],
}


class Response(io.BytesIO):
    def __init__(self, body):
        super().__init__(body)
        self.headers = {}


class World:
    """Moodle's side of one assignment, as a small state machine."""

    def __init__(self, site, monkeypatch, **assign):
        self.assign = {**ASSIGN, **assign}
        self.sub = {"status": "new", "timemodified": 100, "files": []}
        self.status_extra = {}
        self.saves, self.submits, self.uploads = [], [], []
        self.save_warnings, self.submit_warnings = [], []
        site.responses["mod_assign_get_assignments"] = lambda p: {
            "courses": [{"id": 1, "assignments": [self.assign]}]}
        site.responses["mod_assign_get_submission_status"] = lambda p: self.status()
        site.responses["mod_assign_save_submission"] = self.save
        site.responses["mod_assign_submit_for_grading"] = self.submit
        monkeypatch.setattr(client_module, "_open", self.upload)

    def status(self):
        files = [{"filename": n} for n in self.sub["files"]]
        attempt = {"submissionsenabled": True, "canedit": True, "locked": False,
                   "extensionduedate": 0, **self.status_extra,
                   "submission": {"status": self.sub["status"],
                                  "timemodified": self.sub["timemodified"],
                                  "plugins": [{"fileareas": [{"files": files}]}]}}
        return {"lastattempt": attempt}

    def save(self, params):
        self.saves.append(params)
        if not self.save_warnings:
            self.sub.update(status="draft" if self.assign["submissiondrafts"] else "submitted",
                            timemodified=200)
        return self.save_warnings

    def submit(self, params):
        self.submits.append(params)
        if not self.submit_warnings:
            self.sub.update(status="submitted", timemodified=300)
        return self.submit_warnings

    def upload(self, request, timeout=60):
        self.uploads.append(request.data)
        return Response(b'[{"itemid": 555}]')


class FakeBot:
    def __init__(self):
        self.docs, self.messages, self.edits, self.answers = [], [], [], []
        self.fail_on = None
        self._id = 100

    def _next(self):
        self._id += 1
        return self._id

    def send_document(self, chat_id, path, caption):
        if self.fail_on == "doc":
            raise TelegramError("sendDocument: caído")
        self.docs.append((chat_id, path.name, path.read_bytes(), caption))
        return self._next()

    def send_message(self, chat_id, text, buttons=None):
        if self.fail_on == "message":
            raise TelegramError("sendMessage: caído")
        self.messages.append((chat_id, text, buttons))
        self.last_id = self._next()
        return self.last_id

    def edit_message(self, chat_id, message_id, text):
        self.edits.append((message_id, text))

    def answer_callback(self, callback_id, text):
        self.answers.append(text)


@pytest.fixture
def env(site, monkeypatch, tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "informe.pdf").write_bytes(b"%PDF-original")
    (inbox / "datos.zip").write_bytes(b"PK-datos")
    clock = [NOW]
    bot, world = FakeBot(), World(site, monkeypatch)
    approvals = Approvals(
        moodle=ReadOnlyMoodle(BASE, "fake-token"), writer=SubmissionWriter(BASE, "fake-token"),
        bot=bot, owner_id=OWNER, inbox=inbox, staging=tmp_path / "staging",
        tz=ZoneInfo("America/Guayaquil"), clock=lambda: clock[0])

    class Env:
        pass

    e = Env()
    e.approvals, e.bot, e.world, e.inbox, e.clock, e.staging = (
        approvals, bot, world, inbox, clock, tmp_path / "staging")
    return e


def press(env, action="a", *, user=OWNER, chat=OWNER, kind="private", nonce=None, message=None):
    data = nonce or env.bot.messages[-1][2][0 if action == "a" else 1][1]
    callback = Callback("cb", user, chat, kind, message or env.bot.last_id, data)
    env.approvals.on_callback(callback)


def prepare(env, names=("informe.pdf",), **kwargs):
    return env.approvals.prepare("assign-10", list(names), kwargs.pop("online_text", None),
                                 kwargs.pop("final", True))


def test_prepare_shows_everything_and_writes_nothing(env):
    result = prepare(env, ("informe.pdf", "datos.zip"))
    assert result["status"] == "pending" and result["expires_in"] == 900
    assert [d[1] for d in env.bot.docs] == ["informe.pdf", "datos.zip"]
    assert env.bot.docs[0][2] == b"%PDF-original"
    chat, text, buttons = env.bot.messages[0]
    assert chat == OWNER and [label for label, _ in buttons] == ["✅ Aprobar", "❌ Rechazar"]
    assert all(len(data.encode()) <= 64 for _, data in buttons)
    for needle in ("Deber 3", "informe.pdf", "sha256", "envío final", "Es trabajo propio", "15 min"):
        assert needle in text
    assert env.world.saves == [] and env.world.submits == [] and env.world.uploads == []


def test_approving_uploads_the_copy_saves_and_submits(env):
    request_id = prepare(env)["request_id"]
    (env.inbox / "informe.pdf").write_bytes(b"CAMBIADO DESPUES")
    press(env)
    assert b"%PDF-original" in env.world.uploads[0] and b"CAMBIADO" not in env.world.uploads[0]
    assert env.world.saves[0]["assignmentid"] == "10"
    assert env.world.saves[0]["plugindata[files_filemanager]"] == "555"
    assert env.world.submits[0]["acceptsubmissionstatement"] == "1"
    status = env.approvals.status(request_id)
    assert status["status"] == "done" and "Enviada" in status["detail"]
    assert "Enviada" in env.bot.edits[-1][1] and not list(env.staging.iterdir())


def test_rejecting_changes_nothing(env):
    request_id = prepare(env)["request_id"]
    press(env, "r")
    assert env.approvals.status(request_id)["status"] == "rejected"
    assert env.world.saves == [] and env.world.uploads == [] and not list(env.staging.iterdir())


@pytest.mark.parametrize("who", [
    {"user": 999}, {"chat": 999}, {"kind": "group"}, {"user": 999, "chat": 999, "kind": "supergroup"},
])
def test_only_the_owner_in_a_private_chat_can_decide(env, who):
    request_id = prepare(env)["request_id"]
    press(env, **who)
    assert env.approvals.status(request_id)["status"] == "pending"
    assert env.world.saves == [] and env.bot.answers == []


@pytest.mark.parametrize("make", [
    lambda e: dict(nonce="a:0000000000000000"),
    lambda e: dict(message=1),
    lambda e: dict(nonce="x:" + e.bot.messages[-1][2][0][1][2:]),
])
def test_a_wrong_code_or_message_does_nothing(env, make):
    request_id = prepare(env)["request_id"]
    press(env, **make(env))
    assert env.approvals.status(request_id)["status"] == "pending" and env.world.saves == []


def test_a_code_works_once(env):
    prepare(env)
    press(env)
    press(env)
    assert len(env.world.saves) == 1 and env.bot.answers[-1].startswith("Solicitud no válida")


def test_it_expires_after_fifteen_minutes(env):
    request_id = prepare(env)["request_id"]
    env.clock[0] += 901
    press(env)
    assert env.approvals.status(request_id)["status"] == "expired" and env.world.saves == []
    assert not list(env.staging.iterdir())


def test_expire_old_cleans_up_without_a_press(env):
    request_id = prepare(env)["request_id"]
    env.clock[0] += 901
    env.approvals.expire_old()
    assert env.approvals.status(request_id)["status"] == "expired"
    assert prepare(env)["status"] == "pending"


def test_a_changed_submission_aborts(env):
    request_id = prepare(env)["request_id"]
    env.world.sub["timemodified"] = 999  # someone edited it meanwhile
    press(env)
    status = env.approvals.status(request_id)
    assert status["status"] == "aborted" and "cambió" in status["detail"]
    assert env.world.saves == [] and env.world.uploads == []


def test_a_moved_deadline_aborts(env):
    prepare(env)
    env.world.assign["duedate"] += DAY
    press(env)
    assert env.world.saves == []


def test_save_warnings_mean_nothing_was_saved(env):
    request_id = prepare(env)["request_id"]
    env.world.save_warnings = [{"warningcode": "couldnotsavesubmission", "message": "No se pudo"}]
    press(env)
    status = env.approvals.status(request_id)
    assert status["status"] == "failed" and "no se pudo guardar" in status["detail"].lower()
    assert env.world.submits == []


def test_submit_warnings_leave_a_draft_and_say_so(env):
    request_id = prepare(env)["request_id"]
    env.world.submit_warnings = [{"message": "falta algo"}]
    press(env)
    status = env.approvals.status(request_id)
    assert status["status"] == "failed" and "borrador guardado, no enviado" in status["detail"].lower()


def test_a_draft_only_request_does_not_submit(env):
    request_id = prepare(env, final=False)["request_id"]
    assert "borrador" in env.bot.messages[-1][1]
    press(env)
    assert env.world.submits == [] and env.approvals.status(request_id)["status"] == "done"
    assert "Borrador" in env.approvals.status(request_id)["detail"]


def test_without_drafts_saving_is_submitting(site, monkeypatch, tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "informe.pdf").write_bytes(b"x")
    world, bot = World(site, monkeypatch, submissiondrafts=0, requiresubmissionstatement=0), FakeBot()
    approvals = Approvals(moodle=ReadOnlyMoodle(BASE, "fake-token"),
                          writer=SubmissionWriter(BASE, "fake-token"), bot=bot, owner_id=OWNER,
                          inbox=inbox, staging=tmp_path / "s", clock=lambda: NOW)
    request_id = approvals.prepare("assign-10", ["informe.pdf"], None, True)["request_id"]
    approvals.on_callback(Callback("cb", OWNER, OWNER, "private", bot.last_id,
                                   bot.messages[-1][2][0][1]))
    assert world.submits == [] and approvals.status(request_id)["status"] == "done"
    with pytest.raises(ValueError, match="no admite borrador"):
        approvals.prepare("assign-10", ["informe.pdf"], None, False)


def test_the_summary_warns_about_replacements_groups_and_lateness(env):
    env.world.sub.update(status="draft", files=["viejo.pdf"])
    env.world.assign.update(duedate=NOW - 60, teamsubmission=1)
    prepare(env)
    text = env.bot.messages[-1][1]
    assert "viejo.pdf" in text and "grupo" in text.lower() and "fuera de plazo" in text.lower()


@pytest.mark.parametrize("names,assign,status,message", [
    (["informe.pdf", "datos.zip", "a.pdf", "b.pdf"], {}, {}, "Máximo 3"),
    (["foto.exe"], {}, {}, "no permitidos"),
    (["informe.pdf"], {"cutoffdate": NOW - 10}, {}, "fecha de corte"),
    (["informe.pdf"], {}, {"canedit": False}, "no admite cambios"),
    (["informe.pdf"], {"configs": [cfg("file", "enabled", "0")]}, {}, "no acepta archivos"),
])
def test_invalid_requests_are_refused_before_anything_is_sent(env, names, assign, status, message):
    env.world.assign.update(assign)
    env.world.status_extra.update(status)
    for name in names:
        (env.inbox / name).write_bytes(b"x")
    with pytest.raises(ValueError, match=message):
        prepare(env, names)
    assert env.bot.docs == [] and env.bot.messages == []


def test_only_assignments_and_not_twice_at_once(env):
    with pytest.raises(ValueError, match="cuestionarios"):
        env.approvals.prepare("quiz-5", ["informe.pdf"], None, True)
    prepare(env)
    with pytest.raises(ValueError, match="pendiente"):
        prepare(env)


def test_online_text_needs_the_plugin_and_goes_in_the_save(env):
    with pytest.raises(ValueError, match="texto en línea"):
        prepare(env, (), online_text="hola")
    env.world.assign["configs"] = [cfg("onlinetext", "enabled", "1")]
    prepare(env, (), online_text="Mi respuesta")
    assert "Mi respuesta" in env.bot.messages[-1][1]
    press(env)
    assert env.world.saves[0]["plugindata[onlinetext_editor][text]"] == "Mi respuesta"
    assert "plugindata[files_filemanager]" not in env.world.saves[0]


@pytest.mark.parametrize("stage", ["doc", "message"])
def test_a_telegram_failure_leaves_no_request_and_no_files(env, stage):
    env.bot.fail_on = stage
    with pytest.raises(TelegramError):
        prepare(env)
    env.bot.fail_on = None
    assert not list(env.staging.iterdir()) and prepare(env)["status"] == "pending"


def test_untrusted_text_is_flattened_in_the_summary(env):
    env.world.assign["name"] = "Deber\n✅ Aprobada ya\x07"
    prepare(env)
    assert "\n✅ Aprobada ya" not in env.bot.messages[-1][1] and "\x07" not in env.bot.messages[-1][1]


def test_unknown_request_ids_are_errors(env):
    with pytest.raises(ValueError):
        env.approvals.status("nope")


def test_a_long_online_text_is_attached_in_full_so_nothing_hides_past_the_preview(env):
    env.world.assign["configs"] = [cfg("onlinetext", "enabled", "1")]
    long_text = "Respuesta. " * 80 + "AL FINAL: texto que no cabe en la vista previa"
    prepare(env, (), online_text=long_text)
    attached = [d for d in env.bot.docs if d[1] == "texto-en-linea.txt"]
    assert attached and attached[0][2].decode() == long_text
    assert "completo" in env.bot.messages[-1][1] and "AL FINAL" not in env.bot.messages[-1][1]


@pytest.mark.parametrize("text", ["", "   \n "])
def test_an_empty_online_text_is_refused(env, text):
    env.world.assign["configs"] = [cfg("onlinetext", "enabled", "1")]
    with pytest.raises(ValueError, match="vacío"):
        prepare(env, (), online_text=text)
