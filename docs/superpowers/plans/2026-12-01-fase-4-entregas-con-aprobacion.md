# Entregas con aprobación — Plan de implementación (fase 4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** El agente puede preparar la entrega de una tarea de Moodle, pero solo se ejecuta si Dax la aprueba tocando un botón en un bot de Telegram propio del broker.

**Architecture:** `moodle_prepare_submission` valida, congela una copia de los archivos y manda a Dax los archivos y un resumen con botones. Un hilo del broker escucha las pulsaciones; solo la de Dax, en chat privado, con un código de un solo uso y antes de 15 minutos, dispara la ejecución. El agente no tiene ninguna herramienta que apruebe.

**Tech Stack:** Python >= 3.11, SDK `mcp` 2.3, API de bots de Telegram por `urllib`, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-moodle-sp-sync-design.md` (secciones 6.3 y 6.4). Depende de la fase 2.

## Global Constraints

- Repo: `/home/daxrpm/Desktop/Projects/moodle-tasks-scrapper`. Rama `feat/entregas`, creada desde `feat/sync-avisos`. Sin push sin orden de Dax.
- Sin dependencias nuevas.
- Solo tareas (`assign`); los cuestionarios no se pueden entregar.
- Las dos únicas funciones de escritura permitidas son `mod_assign_save_submission` y `mod_assign_submit_for_grading`, y solo desde `Approvals`.
- Ningún secreto (token de Moodle, del bot, Bearer) en resultados, errores, registros ni mensajes de Telegram.
- Todo texto de Moodle que llega a Telegram o al agente se aplana a líneas simples.
- Sin las tres variables de entregas (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID`, `BROKER_INBOX`) el broker arranca sin herramientas de entrega.
- Ningún test envía nada a la cuenta real de Moodle ni a Telegram.
- Cada commit termina con `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

Fuera de esta fase: instalar el servicio y crear el bot (fase 5).

## Hechos comprobados el 2026-12-01 (código oficial de Moodle 3.8; la EPN corre 3.8.3)

- `mod_assign_save_submission(assignmentid, plugindata)` y `mod_assign_submit_for_grading(assignmentid, acceptsubmissionstatement)` devuelven **avisos** (lista), no excepciones: una lista no vacía es un fallo.
- Claves de `plugindata`: `files_filemanager` (id de borrador) y `onlinetext_editor` (`text`, `format`, `itemid`).
- `/webservice/upload.php`: POST multipart con el campo `token`; los archivos de una misma petición comparten `itemid`; responde una lista JSON con `itemid`.
- `get_assignments` trae `submissiondrafts`, `requiresubmissionstatement`, `submissionstatement`, `cutoffdate`, `teamsubmission` y `configs` (`subtype`, `plugin`, `name`, `value`: `enabled`, `maxfilesubmissions`, `maxsubmissionsizebytes`, `filetypeslist`).
- `get_submission_status` trae en `lastattempt`: `submissionsenabled`, `canedit`, `locked`, `extensionduedate` y `submission.{status,timemodified}`.
- Telegram: los bots envían archivos de hasta 50 MB; `callback_data` admite 1 a 64 bytes; `getUpdates` acepta `allowed_updates`.
- Guardar archivos **reemplaza** el conjunto completo de la entrega.

## File Structure

| Archivo | Responsabilidad |
|---|---|
| `moodle_tasks/client.py` | `encode_multipart`, `Moodle.upload_files` |
| `moodle_tasks/broker/gateway.py` | `SubmissionWriter` con lista cerrada de escritura |
| `moodle_tasks/broker/files.py` | `Frozen`, `freeze` (bandeja de entrada) |
| `moodle_tasks/broker/telegram.py` (nuevo) | `Bot`, `Callback`, `Poller` |
| `moodle_tasks/broker/approvals.py` (nuevo) | Solicitudes, aprobación y ejecución |
| `moodle_tasks/broker/config.py` | Variables de entregas |
| `moodle_tasks/broker/server.py` | Dos herramientas nuevas |
| `moodle_tasks/broker/__main__.py` | `build_runtime` y arranque del hilo |
| `tests/test_submission_io.py`, `test_inbox.py`, `test_telegram.py`, `test_approvals.py` | Pruebas |

---

### Task 1: Subida de archivos y lista de escritura

**Files:**
- Modify: `moodle_tasks/client.py`, `moodle_tasks/broker/gateway.py`
- Test: `tests/test_submission_io.py`

**Interfaces:**
- Produces:
  - `encode_multipart(fields: dict[str, str], files: list[tuple[str, str, bytes]]) -> tuple[bytes, str]` (cuerpo, `Content-Type`)
  - `Moodle.upload_files(files: list[Path]) -> int` (id del borrador)
  - `gateway.WRITE_FUNCTIONS`, `gateway.SubmissionWriter(ReadOnlyMoodle)` con `write(function, **params)`

- [ ] **Step 1: Rama y línea base**

```bash
cd /home/daxrpm/Desktop/Projects/moodle-tasks-scrapper && git add -A docs && git commit -m "docs: phase 3 review and phase 4 plan

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>" && git switch -c feat/entregas && uv run pytest -q
```

Expected: todos los tests pasan.

- [ ] **Step 2: Tests que fallan**

`tests/test_submission_io.py`:

```python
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
```

Run: `uv run pytest tests/test_submission_io.py -q`
Expected: FAIL (`cannot import name 'encode_multipart'`).

- [ ] **Step 3: Implementar**

En `client.py`: añadir `import secrets` junto a los imports y, antes de `class Moodle`:

```python
def encode_multipart(fields: dict[str, str],
                     files: list[tuple[str, str, bytes]]) -> tuple[bytes, str]:
    boundary = "----moodletasks" + secrets.token_hex(12)
    out = bytearray()
    for name, value in fields.items():
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n").encode()
    for field, filename, data in files:
        safe = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
                f'filename="{safe}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"
```

Al final de la clase `Moodle`:

```python
    def upload_files(self, files: list[Path]) -> int:
        """Puts files in one new draft area of the user and returns its item id."""
        body, content_type = encode_multipart(
            {"token": self.token, "itemid": "0"},
            [(f"file_{i}", p.name, p.read_bytes()) for i, p in enumerate(files, 1)])
        request = urllib.request.Request(
            f"{self.base_url}/webservice/upload.php", data=body,
            headers={"User-Agent": USER_AGENT, "Content-Type": content_type})
        try:
            with _open(request, timeout=300) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise MoodleError(f"HTTP {e.code} al subir los archivos") from e
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise MoodleError(f"No se pudieron subir los archivos: {type(e).__name__}") from None
        if isinstance(payload, dict):
            raise MoodleError(payload.get("error", "error al subir"), payload.get("errorcode"))
        if not payload or "itemid" not in payload[0]:
            raise MoodleError("Moodle no devolvió el borrador de archivos")
        return int(payload[0]["itemid"])
```

En `gateway.py`, añadir al final:

```python
WRITE_FUNCTIONS = frozenset({"mod_assign_save_submission", "mod_assign_submit_for_grading"})


class SubmissionWriter(ReadOnlyMoodle):
    """Reads like its parent and may also run the two submission functions.

    Only the approval executor holds one; no tool receives it.
    """

    def write(self, function: str, **params: Any) -> Any:
        if function not in WRITE_FUNCTIONS:
            raise MoodleError(f"Función no permitida: {function}")
        return Moodle.call(self, function, **params)
```

- [ ] **Step 4: Verificar y commit**

Run: `uv run pytest -q -W error`
Expected: PASS.

```bash
git add moodle_tasks tests && git commit -m "feat(broker): upload files and allow only the two submission writes

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Bandeja de entrada

**Files:**
- Modify: `moodle_tasks/broker/files.py`
- Test: `tests/test_inbox.py`

**Interfaces:**
- Produces: `Frozen(name, path, size, sha256)`, `freeze(inbox: Path, names: list[str], dest: Path, max_bytes: int = MAX_FILE_BYTES, max_files: int = 10) -> list[Frozen]`

- [ ] **Step 1: Tests que fallan**

`tests/test_inbox.py`:

```python
import hashlib

import pytest

from moodle_tasks.broker.files import freeze


@pytest.fixture
def inbox(tmp_path):
    folder = tmp_path / "inbox"
    folder.mkdir()
    (folder / "informe.pdf").write_bytes(b"%PDF-original")
    return folder


def test_freeze_copies_and_hashes(inbox, tmp_path):
    [f] = freeze(inbox, ["informe.pdf"], tmp_path / "stage")
    assert (f.name, f.size) == ("informe.pdf", 13)
    assert f.sha256 == hashlib.sha256(b"%PDF-original").hexdigest()
    assert f.path.read_bytes() == b"%PDF-original"


def test_later_changes_to_the_source_do_not_reach_the_copy(inbox, tmp_path):
    [f] = freeze(inbox, ["informe.pdf"], tmp_path / "stage")
    (inbox / "informe.pdf").write_bytes(b"cambiado")
    assert f.path.read_bytes() == b"%PDF-original"


@pytest.mark.parametrize("name", [
    "../secreto", "a/b.pdf", "/etc/passwd", ".oculto", "..", "a\\b", "a\x00b", "",
])
def test_names_must_be_plain_file_names(inbox, tmp_path, name):
    with pytest.raises(ValueError):
        freeze(inbox, [name], tmp_path / "stage")
    assert not (tmp_path / "stage").exists()


def test_symlinks_directories_and_missing_files_are_refused(inbox, tmp_path):
    (tmp_path / "secreto.txt").write_text("x")
    (inbox / "enlace.pdf").symlink_to(tmp_path / "secreto.txt")
    (inbox / "carpeta").mkdir()
    for name in ("enlace.pdf", "carpeta", "no-existe.pdf"):
        with pytest.raises(ValueError):
            freeze(inbox, [name], tmp_path / f"stage-{name}")
        assert not (tmp_path / f"stage-{name}").exists()


def test_limits_and_duplicates(inbox, tmp_path):
    with pytest.raises(ValueError, match="supera"):
        freeze(inbox, ["informe.pdf"], tmp_path / "s1", max_bytes=5)
    with pytest.raises(ValueError):
        freeze(inbox, ["informe.pdf", "informe.pdf"], tmp_path / "s2")
    with pytest.raises(ValueError):
        freeze(inbox, [], tmp_path / "s3")
    with pytest.raises(ValueError):
        freeze(inbox, ["a.pdf", "b.pdf"], tmp_path / "s4", max_files=1)
    assert not (tmp_path / "s1").exists()


def test_a_missing_inbox_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="bandeja"):
        freeze(tmp_path / "nada", ["a.pdf"], tmp_path / "stage")
```

Run: `uv run pytest tests/test_inbox.py -q`
Expected: FAIL (`cannot import name 'freeze'`).

- [ ] **Step 2: Implementar**

En `files.py`, ampliar los imports a:

```python
import hashlib
import os
import re
import secrets
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
```

y añadir al final:

```python
@dataclass(frozen=True)
class Frozen:
    name: str
    path: Path
    size: int
    sha256: str


def _plain_name(name: str) -> bool:
    return bool(name) and name == PurePosixPath(name).name and not name.startswith(".") \
        and "\\" not in name and "\x00" not in name


def freeze(inbox: Path, names: list[str], dest: Path, max_bytes: int = MAX_FILE_BYTES,
           max_files: int = 10) -> list[Frozen]:
    """Copies files out of the agent-writable inbox into a private directory.

    Files are opened relative to the inbox without following links, so a name
    can neither climb out of it nor point at a secret through a symlink. What
    gets uploaded is the copy, never the original.
    """
    if not names:
        raise ValueError("Indica al menos un archivo de la bandeja")
    if len(names) > max_files or len(set(names)) != len(names):
        raise ValueError("Demasiados archivos o nombres repetidos")
    for name in names:
        if not _plain_name(name):
            raise ValueError(f"Nombre de archivo no válido: {name!r}")
    try:
        dir_fd = os.open(inbox, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise ValueError("La bandeja de entrada no existe") from None
    frozen: list[Frozen] = []
    try:
        dest.mkdir(mode=0o700, parents=True)
        for name in names:
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
            except OSError:
                raise ValueError(
                    f"No se puede abrir {name!r} en la bandeja (¿existe? ¿es un enlace?)") from None
            with os.fdopen(fd, "rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise ValueError(f"{name!r} no es un archivo regular")
                digest, size, target = hashlib.sha256(), 0, dest / name
                with target.open("xb") as out:
                    while chunk := source.read(65536):
                        size += len(chunk)
                        if size > max_bytes:
                            raise ValueError(f"{name!r} supera {max_bytes} bytes")
                        digest.update(chunk)
                        out.write(chunk)
            frozen.append(Frozen(name, target, size, digest.hexdigest()))
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    finally:
        os.close(dir_fd)
    return frozen
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q -W error`
Expected: PASS.

```bash
git add moodle_tasks tests && git commit -m "feat(broker): freeze inbox files into a private copy

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Bot de Telegram

**Files:**
- Create: `moodle_tasks/broker/telegram.py`
- Test: `tests/test_telegram.py`

**Interfaces:**
- Consumes: `encode_multipart` (Task 1).
- Produces:
  - `TelegramError`, `Callback(id, user_id, chat_id, chat_type, message_id, data)`
  - `Bot(token, request=...)`: `send_message(chat_id, text, buttons=None) -> int`, `send_document(chat_id, path, caption) -> int`, `edit_message(chat_id, message_id, text) -> None`, `answer_callback(callback_id, text) -> None`, `get_updates(offset, timeout=25) -> tuple[list[Callback], int | None]`
  - `Poller(bot, handler, tick, pause=time.sleep)` (hilo demonio) con `stop()`

- [ ] **Step 1: Tests que fallan**

`tests/test_telegram.py`:

```python
import io
import json
import urllib.error

import pytest

from moodle_tasks.broker.telegram import Bot, Callback, Poller, TelegramError

TOKEN = "123456789:AAH" + "x" * 32


class Recorder:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, url, body, headers):
        self.calls.append((url, body, headers))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply).encode()


def ok(result):
    return {"ok": True, "result": result}


def test_send_message_with_buttons():
    rec = Recorder(ok({"message_id": 42}))
    assert Bot(TOKEN, rec).send_message(7, "hola", [("Sí", "a:1"), ("No", "r:1")]) == 42
    url, body, _ = rec.calls[0]
    payload = json.loads(body)
    assert url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert payload["chat_id"] == 7 and payload["text"] == "hola"
    assert payload["reply_markup"]["inline_keyboard"] == [[
        {"text": "Sí", "callback_data": "a:1"}, {"text": "No", "callback_data": "r:1"}]]


def test_send_document_is_multipart(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF")
    rec = Recorder(ok({"message_id": 9}))
    assert Bot(TOKEN, rec).send_document(7, tmp_path / "a.pdf", "1/1") == 9
    _, body, headers = rec.calls[0]
    assert headers["Content-Type"].startswith("multipart/form-data")
    assert b'name="chat_id"' in body and b'filename="a.pdf"' in body and b"%PDF" in body


def test_edit_and_answer():
    rec = Recorder(ok({}), ok(True))
    bot = Bot(TOKEN, rec)
    bot.edit_message(7, 42, "listo")
    bot.answer_callback("cb1", "ok")
    assert json.loads(rec.calls[0][1]) == {"chat_id": 7, "message_id": 42, "text": "listo"}
    assert json.loads(rec.calls[1][1])["callback_query_id"] == "cb1"


def test_errors_never_carry_the_token():
    rec = Recorder({"ok": False, "description": "Forbidden: bot was blocked"},
                   OSError(f"fallo con https://api.telegram.org/bot{TOKEN}/x"))
    bot = Bot(TOKEN, rec)
    with pytest.raises(TelegramError, match="blocked"):
        bot.send_message(7, "x")
    with pytest.raises(TelegramError) as info:
        bot.send_message(7, "x")
    assert TOKEN not in str(info.value) and "OSError" in str(info.value)


def test_http_errors_are_read_as_telegram_errors():
    body = io.BytesIO(b'{"ok": false, "description": "Bad Request: chat not found"}')
    rec = Recorder(urllib.error.HTTPError("u", 400, "bad", {}, body))
    with pytest.raises(TelegramError, match="chat not found"):
        Bot(TOKEN, rec).send_message(7, "x")


def test_get_updates_keeps_only_callbacks_and_advances_the_offset():
    rec = Recorder(ok([
        {"update_id": 10, "message": {"text": "hola"}},
        {"update_id": 11, "callback_query": {
            "id": "c1", "from": {"id": 7}, "data": "a:abc",
            "message": {"message_id": 42, "chat": {"id": 7, "type": "private"}}}},
    ]))
    callbacks, offset = Bot(TOKEN, rec).get_updates(5)
    assert offset == 12
    assert callbacks == [Callback("c1", 7, 7, "private", 42, "a:abc")]
    payload = json.loads(rec.calls[0][1])
    assert payload["offset"] == 5 and payload["allowed_updates"] == ["callback_query"]


class FakeBot:
    def __init__(self):
        self.polls = 0

    def get_updates(self, offset):
        self.polls += 1
        if self.polls == 1:
            raise TelegramError("sin red")
        return [Callback("c", 1, 1, "private", 2, "a:x")], 5


def test_poller_survives_errors_and_hands_callbacks_over():
    seen, ticks, pauses = [], [], []
    poller = Poller(FakeBot(), lambda cb: (seen.append(cb), poller.stop()),
                    lambda: ticks.append(1), pause=pauses.append)
    poller.start()
    poller.join(5)
    assert [cb.data for cb in seen] == ["a:x"] and pauses == [5] and ticks


def test_a_failing_handler_does_not_kill_the_poller():
    calls = []

    def handler(cb):
        calls.append(cb)
        if len(calls) == 1:
            raise RuntimeError("bug")
        poller.stop()

    class Bot2:
        def get_updates(self, offset):
            return [Callback("c", 1, 1, "private", 2, "x")], 1

    poller = Poller(Bot2(), handler, lambda: None, pause=lambda s: None)
    poller.start()
    poller.join(5)
    assert len(calls) == 2
```

Run: `uv run pytest tests/test_telegram.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 2: Implementar `moodle_tasks/broker/telegram.py`**

```python
"""The approval bot: a few Bot API calls and a polling loop.

Errors never include the request URL, which carries the bot token.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..client import encode_multipart

log = logging.getLogger("moodle_tasks.broker.telegram")
Transport = Callable[[str, bytes, dict[str, str]], bytes]


class TelegramError(RuntimeError):
    pass


@dataclass(frozen=True)
class Callback:
    id: str
    user_id: int
    chat_id: int
    chat_type: str
    message_id: int
    data: str


def _post(url: str, body: bytes, headers: dict[str, str]) -> bytes:
    request = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


class Bot:
    def __init__(self, token: str, request: Transport = _post):
        self._token = token
        self._request = request

    def _call(self, method: str, payload: dict[str, Any],
              files: list[tuple[str, str, bytes]] | None = None) -> Any:
        url = f"https://api.telegram.org/bot{self._token}/{method}"
        if files:
            body, content_type = encode_multipart({k: str(v) for k, v in payload.items()}, files)
            headers = {"Content-Type": content_type}
        else:
            body, headers = json.dumps(payload).encode(), {"Content-Type": "application/json"}
        try:
            raw = self._request(url, body, headers)
        except urllib.error.HTTPError as e:
            try:
                raw = e.read()  # Telegram explains 4xx errors in JSON
            finally:
                e.close()
        except Exception as e:  # noqa: BLE001 - its text may contain the URL, and the token
            raise TelegramError(f"{method}: {type(e).__name__}") from None
        try:
            data = json.loads(raw)
        except ValueError:
            raise TelegramError(f"{method}: respuesta no válida") from None
        if not data.get("ok"):
            raise TelegramError(f"{method}: {str(data.get('description', 'error'))[:120]}")
        return data["result"]

    def send_message(self, chat_id: int, text: str,
                     buttons: list[tuple[str, str]] | None = None) -> int:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4000]}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": [
                [{"text": label, "callback_data": data} for label, data in buttons]]}
        return self._call("sendMessage", payload)["message_id"]

    def send_document(self, chat_id: int, path: Path, caption: str) -> int:
        return self._call("sendDocument", {"chat_id": chat_id, "caption": caption[:900]},
                          [("document", path.name, path.read_bytes())])["message_id"]

    def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        """Without reply_markup, which also removes the buttons."""
        self._call("editMessageText",
                   {"chat_id": chat_id, "message_id": message_id, "text": text[:4000]})

    def answer_callback(self, callback_id: str, text: str) -> None:
        self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})

    def get_updates(self, offset: int | None, timeout: int = 25) -> tuple[list[Callback], int | None]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        callbacks, next_offset = [], offset
        for update in self._call("getUpdates", payload):
            next_offset = update["update_id"] + 1
            query = update.get("callback_query")
            if not query:
                continue
            message = query.get("message") or {}
            chat = message.get("chat") or {}
            callbacks.append(Callback(
                query["id"], query["from"]["id"], chat.get("id", 0), chat.get("type", ""),
                message.get("message_id", 0), query.get("data", "")))
        return callbacks, next_offset


class Poller(threading.Thread):
    """Long-polls for button presses; nothing a handler does can stop the loop."""

    def __init__(self, bot: Any, handler: Callable[[Callback], None],
                 tick: Callable[[], None], pause: Callable[[float], None] = time.sleep):
        super().__init__(daemon=True, name="telegram-poller")
        self._bot, self._handler, self._tick, self._pause = bot, handler, tick, pause
        self._stopped = threading.Event()

    def stop(self) -> None:
        self._stopped.set()

    def run(self) -> None:
        offset: int | None = None
        while not self._stopped.is_set():
            try:
                callbacks, offset = self._bot.get_updates(offset)
            except TelegramError as e:
                log.warning("Telegram no responde: %s", e)
                self._pause(5)
                continue
            for callback in callbacks:
                try:
                    self._handler(callback)
                except Exception:  # noqa: BLE001 - one bad press must not end the loop
                    log.exception("Error al procesar una pulsación")
            try:
                self._tick()
            except Exception:  # noqa: BLE001
                log.exception("Error al caducar solicitudes")
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q -W error`
Expected: PASS.

```bash
git add moodle_tasks tests && git commit -m "feat(broker): add the approval bot and its poller

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Solicitudes y aprobación

**Files:**
- Create: `moodle_tasks/broker/approvals.py`
- Test: `tests/test_approvals.py`

**Interfaces:**
- Consumes: `fetch_activity`, `assignment_state`, `_parse_uid` (activities), `freeze`/`Frozen`, `ReadOnlyMoodle`/`SubmissionWriter`, `Bot`/`Callback`/`TelegramError`, `clean_line`/`when` (remind).
- Produces:
  - `Approvals(*, moodle, writer, bot, owner_id, inbox, staging, tz=ZoneInfo("America/Guayaquil"), clock=time.time, ttl=900, max_pending=3)`
  - `prepare(uid, names, online_text, final) -> dict` (`request_id`, `status`, `expires_in`)
  - `status(request_id) -> dict` (`request_id`, `status`, `detail`)
  - `on_callback(cb: Callback) -> None`, `expire_old() -> None`
  - Estados: `pending`, `approved`, `done`, `failed`, `rejected`, `expired`, `aborted`

- [ ] **Step 1: Tests que fallan**

`tests/test_approvals.py`:

```python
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
```

Run: `uv run pytest tests/test_approvals.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 2: Implementar `moodle_tasks/broker/approvals.py`**

```python
"""Submissions that run only after Dax approves them in Telegram.

The agent can *prepare* a submission. Nothing reaches Moodle until a tap from
the owner's private chat on the approval bot, which the agent cannot press:
presses are checked against the owner's id, work once, and expire.
"""
from __future__ import annotations

import logging
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..activities import _parse_uid, assignment_state, fetch_activity
from ..client import MoodleError
from ..remind import clean_line, when
from .files import Frozen, freeze
from .gateway import ReadOnlyMoodle, SubmissionWriter
from .telegram import Callback, TelegramError

log = logging.getLogger("moodle_tasks.broker.approvals")
TTL = 900
MAX_PENDING = 3


@dataclass
class Request:
    id: str
    nonce: str
    uid: str
    assign_id: int
    course_id: int
    title: str
    final: bool
    drafts: bool
    requires_statement: int
    files: list[Frozen]
    online_text: str | None
    baseline: dict
    expires: float
    staging: Path
    message_id: int | None = None
    status: str = "pending"
    detail: str = ""


def _config(raw: dict) -> dict:
    values = {(c.get("subtype"), c.get("plugin"), c.get("name")): c.get("value")
              for c in raw.get("configs", [])}

    def get(plugin: str, name: str, default: str = "") -> str:
        return str(values.get(("assignsubmission", plugin, name), default) or default)

    tokens = [t for t in re.split(r"[,;\s]+", get("file", "filetypeslist").lower()) if t]
    return {
        "file_on": get("file", "enabled") == "1", "text_on": get("onlinetext", "enabled") == "1",
        "max_files": int(get("file", "maxfilesubmissions", "0") or 0),
        "max_bytes": int(get("file", "maxsubmissionsizebytes", "0") or 0),
        # Only explicit extensions are checked here; Moodle checks groups like "document".
        "extensions": set(tokens) if tokens and all(t.startswith(".") for t in tokens) else set(),
    }


def _check_open(raw: dict, status: dict, now: int) -> None:
    attempt = status.get("lastattempt") or {}
    if not attempt.get("submissionsenabled") or not attempt.get("canedit") or attempt.get("locked"):
        raise ValueError("La tarea no admite cambios ahora (cerrada, bloqueada o ya calificada)")
    cutoff, extension = raw.get("cutoffdate") or 0, attempt.get("extensionduedate") or 0
    if cutoff and now > cutoff and not (extension and now <= extension):
        raise ValueError("Pasó la fecha de corte de la tarea")


def _check(raw: dict, status: dict, now: int, names: list[str], online_text: str | None,
           final: bool) -> dict:
    cfg = _config(raw)
    if not names and online_text is None:
        raise ValueError("Indica archivos de la bandeja o un texto en línea")
    if names and not cfg["file_on"]:
        raise ValueError("Esta tarea no acepta archivos")
    if online_text is not None and not cfg["text_on"]:
        raise ValueError("Esta tarea no acepta texto en línea")
    if cfg["max_files"] and len(names) > cfg["max_files"]:
        raise ValueError(f"Máximo {cfg['max_files']} archivos en esta tarea")
    bad = [n for n in names if cfg["extensions"] and Path(n).suffix.lower() not in cfg["extensions"]]
    if bad:
        raise ValueError(f"Tipos de archivo no permitidos: {', '.join(bad)}")
    _check_open(raw, status, now)
    if not final and not raw.get("submissiondrafts"):
        raise ValueError("Esta tarea no admite borrador: se envía al guardar")
    return cfg


def _current_files(status: dict) -> list[str]:
    attempt = status.get("lastattempt") or {}
    submission = attempt.get("teamsubmission") or attempt.get("submission") or {}
    return [f.get("filename", "?") for plugin in submission.get("plugins", [])
            for area in plugin.get("fileareas", []) for f in area.get("files", [])]


def _warnings(warnings: list[dict]) -> str:
    return clean_line("; ".join(w.get("message", "") or w.get("warningcode", "") for w in warnings), 200)


class Approvals:
    def __init__(self, *, moodle: ReadOnlyMoodle, writer: SubmissionWriter, bot: Any,
                 owner_id: int, inbox: Path, staging: Path,
                 tz: ZoneInfo = ZoneInfo("America/Guayaquil"),
                 clock=time.time, ttl: int = TTL, max_pending: int = MAX_PENDING):
        self._m, self._w, self._bot, self._owner = moodle, writer, bot, owner_id
        self._inbox, self._staging, self._tz = inbox, staging, tz
        self._clock, self._ttl, self._max = clock, ttl, max_pending
        self._lock = threading.RLock()
        self._requests: dict[str, Request] = {}
        staging.mkdir(mode=0o700, parents=True, exist_ok=True)
        for leftover in staging.iterdir():  # a restart drops pending requests
            shutil.rmtree(leftover, ignore_errors=True)

    # ---- agent side -----------------------------------------------------
    def prepare(self, uid: str, names: list[str], online_text: str | None, final: bool) -> dict:
        self.expire_old()
        kind, number = _parse_uid(uid)
        if kind != "assign":
            raise ValueError("Solo se pueden entregar tareas; los cuestionarios no")
        with self._lock:
            pending = [r for r in self._requests.values() if r.status == "pending"]
            if len(pending) >= self._max:
                raise ValueError("Hay demasiadas solicitudes pendientes de aprobación")
            if any(r.uid == uid for r in pending):
                raise ValueError("Ya hay una solicitud pendiente para esta tarea")
        now = int(self._clock())
        activity = fetch_activity(self._m, uid, now)
        if activity is None:
            raise ValueError(f"No existe la tarea {uid!r} en los cursos vigentes")
        raw = next(a for a in self._m.assignments([activity.course_id]) if a["id"] == number)
        status = self._m.submission_status(number)
        cfg = _check(raw, status, now, names, online_text, final)

        request_id, nonce = secrets.token_hex(6), secrets.token_hex(8)
        stage = self._staging / request_id
        frozen = freeze(self._inbox, names, stage) if names else []
        try:
            for item in frozen:
                if cfg["max_bytes"] and item.size > cfg["max_bytes"]:
                    raise ValueError(f"{item.name!r} supera el máximo de la tarea "
                                     f"({cfg['max_bytes']} bytes)")
            attempt = status.get("lastattempt") or {}
            submission = attempt.get("teamsubmission") or attempt.get("submission") or {}
            request = Request(
                id=request_id, nonce=nonce, uid=uid, assign_id=number,
                course_id=activity.course_id, title=activity.title, final=final,
                drafts=bool(raw.get("submissiondrafts")),
                requires_statement=1 if raw.get("requiresubmissionstatement") else 0,
                files=frozen, online_text=online_text,
                baseline={"timemodified": submission.get("timemodified"),
                          "status": submission.get("status"),
                          "duedate": raw.get("duedate"),
                          "extension": attempt.get("extensionduedate") or 0},
                expires=self._clock() + self._ttl, staging=stage)
            with self._lock:
                self._requests[request_id] = request
            try:
                request.message_id = self._send(request, raw, status, activity.course, now)
            except BaseException:
                with self._lock:
                    self._requests.pop(request_id, None)
                raise
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        log.info("solicitud %s preparada: %s sha256=%s", request_id, uid,
                 ",".join(f.sha256[:12] for f in frozen))
        return {"request_id": request_id, "status": "pending", "expires_in": self._ttl}

    def status(self, request_id: str) -> dict:
        self.expire_old()
        with self._lock:
            request = self._requests.get(request_id)
        if request is None:
            raise ValueError("Solicitud desconocida")
        return {"request_id": request_id, "status": request.status, "detail": request.detail}

    # ---- the message Dax sees ---------------------------------------------
    def _send(self, req: Request, raw: dict, status: dict, course: str, now: int) -> int:
        for i, item in enumerate(req.files, 1):
            self._bot.send_document(self._owner, item.path,
                                    f"{i}/{len(req.files)} · {item.name}\nsha256 {item.sha256}")
        attempt = status.get("lastattempt") or {}
        deadline = attempt.get("extensionduedate") or raw.get("duedate") or None
        lines = ["📤 Entrega pendiente de tu aprobación", "",
                 f"Materia: {clean_line(course, 80)}", f"Tarea: {clean_line(req.title)}"]
        if deadline:
            lines.append(when(deadline, now, self._tz) + (" — ⚠ fuera de plazo" if now > deadline else ""))
        lines.append("Tipo: envío final" if req.final else "Tipo: borrador (no se envía a calificar)")
        if req.files:
            lines.append("Archivos (reemplazan por completo los actuales):")
            lines += [f" • {clean_line(f.name, 60)} — {f.size / 1024:.0f} KB — sha256 {f.sha256[:16]}…"
                      for f in req.files]
        if req.online_text is not None:
            lines.append(f"Texto en línea ({len(req.online_text)} caracteres): "
                         f"{clean_line(req.online_text, 300)}")
        current = _current_files(status)
        lines.append("Entrega actual que se reemplaza: " + (", ".join(clean_line(n, 60) for n in current)
                                                            if current else "ninguna"))
        if raw.get("teamsubmission"):
            lines.append("⚠ Entrega de grupo: afecta a todo el grupo")
        if req.requires_statement and req.final:
            statement = clean_line(raw.get("submissionstatement") or "declaración de autoría", 300)
            lines.append(f"Declaración que aceptas al aprobar: «{statement}»")
        lines += ["", f"Caduca en {self._ttl // 60} min"]
        return self._bot.send_message(self._owner, "\n".join(lines),
                                      [("✅ Aprobar", f"a:{req.nonce}"), ("❌ Rechazar", f"r:{req.nonce}")])

    # ---- Dax side ---------------------------------------------------------
    def on_callback(self, cb: Callback) -> None:
        if cb.user_id != self._owner or cb.chat_id != self._owner or cb.chat_type != "private":
            log.warning("pulsación de un usuario no autorizado ignorada")
            return
        action, _, nonce = cb.data.partition(":")
        with self._lock:
            request = next((r for r in self._requests.values() if r.nonce == nonce), None)
            if (action not in ("a", "r") or request is None or request.status != "pending"
                    or request.message_id != cb.message_id):
                self._answer(cb, "Solicitud no válida o ya resuelta")
                return
            if self._clock() > request.expires:
                self._finish(request, "expired", "Caducó antes de aprobarse")
                self._answer(cb, "Caducó")
                return
            request.status = "approved" if action == "a" else "rejected"  # claimed: single use
        if action == "r":
            self._finish(request, "rejected", "Rechazada por Dax")
            self._answer(cb, "Rechazada")
            return
        self._answer(cb, "Aprobada, enviando…")
        self._execute(request)

    def expire_old(self) -> None:
        with self._lock:
            for request in list(self._requests.values()):
                if request.status == "pending" and self._clock() > request.expires:
                    self._finish(request, "expired", "Caducó antes de aprobarse")

    def _answer(self, cb: Callback, text: str) -> None:
        try:
            self._bot.answer_callback(cb.id, text)
        except TelegramError as e:
            log.warning("no se pudo responder a la pulsación: %s", e)

    def _finish(self, request: Request, status: str, detail: str) -> None:
        request.status, request.detail = status, detail
        shutil.rmtree(request.staging, ignore_errors=True)
        icon = {"done": "✅", "rejected": "❌", "expired": "⌛"}.get(status, "⚠")
        try:
            if request.message_id is not None:
                self._bot.edit_message(self._owner, request.message_id,
                                       f"{icon} {clean_line(request.title)}: {detail}")
        except TelegramError as e:
            log.warning("no se pudo actualizar el mensaje: %s", e)
        log.info("solicitud %s: %s (%s)", request.id, status, detail)

    # ---- the only place that writes to Moodle -------------------------------
    def _execute(self, req: Request) -> None:
        try:
            now = int(self._clock())
            raw = next(a for a in self._m.assignments([req.course_id]) if a["id"] == req.assign_id)
            status = self._m.submission_status(req.assign_id)
            self._revalidate(req, raw, status, now)
            plugindata: dict[str, Any] = {}
            if req.files:
                plugindata["files_filemanager"] = self._w.upload_files([f.path for f in req.files])
            if req.online_text is not None:
                plugindata["onlinetext_editor"] = {"text": req.online_text, "format": 2, "itemid": 0}
            warnings = self._w.write("mod_assign_save_submission", assignmentid=req.assign_id,
                                     plugindata=plugindata)
            if warnings:
                return self._finish(req, "failed", f"No se pudo guardar: {_warnings(warnings)}")
            if req.final and req.drafts:
                warnings = self._w.write("mod_assign_submit_for_grading", assignmentid=req.assign_id,
                                         acceptsubmissionstatement=req.requires_statement)
                if warnings:
                    return self._finish(req, "failed",
                                        f"Borrador guardado, NO enviado: {_warnings(warnings)}")
            submitted, _ = assignment_state(self._m.submission_status(req.assign_id), False)
            if req.final and not submitted:
                return self._finish(req, "failed", "Moodle no confirma el envío; revisa la tarea")
            self._finish(req, "done", "Enviada" if req.final else "Borrador guardado")
        except ValueError as e:
            self._finish(req, "aborted", str(e))
        except MoodleError as e:
            self._finish(req, "failed", clean_line(str(e).replace(self._w.token, "***"), 200))
        except Exception:  # noqa: BLE001 - reported to Dax, never silent
            log.exception("error inesperado en la solicitud %s", req.id)
            self._finish(req, "failed", "Error inesperado; revisa la tarea en Moodle")

    def _revalidate(self, req: Request, raw: dict, status: dict, now: int) -> None:
        _check_open(raw, status, now)
        attempt = status.get("lastattempt") or {}
        submission = attempt.get("teamsubmission") or attempt.get("submission") or {}
        if (submission.get("timemodified"), submission.get("status")) != (
                req.baseline["timemodified"], req.baseline["status"]):
            raise ValueError("La entrega cambió desde que se preparó; no se envió nada")
        if (raw.get("duedate"), attempt.get("extensionduedate") or 0) != (
                req.baseline["duedate"], req.baseline["extension"]):
            raise ValueError("La fecha límite cambió desde que se preparó; no se envió nada")
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q -W error`
Expected: PASS. Si un test de `World` falla por la forma de los parámetros aplanados de Moodle, ajustar el test al formato real (`plugindata[files_filemanager]`), no el código.

```bash
git add moodle_tasks tests && git commit -m "feat(broker): approve submissions from Telegram before they run

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Configuración, herramientas y arranque

**Files:**
- Modify: `moodle_tasks/broker/config.py`, `moodle_tasks/broker/server.py`, `moodle_tasks/broker/__main__.py`, `.env.example`
- Test: `tests/test_submission_tools.py`

**Interfaces:**
- Produces:
  - `Config.telegram_token`, `Config.owner_id`, `Config.inbox`, `Config.staging`, `Config.submissions_enabled`
  - `build_server(moodle, outbox, clock=time.time, approvals=None)`; con `approvals`, herramientas `moodle_prepare_submission(uid, files, online_text=None, final=True)` y `moodle_submission_request(request_id)`
  - `Runtime(app, poller)`, `build_runtime(config)`; `build_app(config)` sigue devolviendo la app

- [ ] **Step 1: Tests que fallan**

`tests/test_submission_tools.py`:

```python
import asyncio

import pytest
from mcp import Client

from moodle_tasks.broker.__main__ import build_runtime
from moodle_tasks.broker.approvals import Approvals
from moodle_tasks.broker.config import load_config
from moodle_tasks.broker.files import Outbox
from moodle_tasks.broker.gateway import ReadOnlyMoodle, SubmissionWriter
from moodle_tasks.broker.server import build_server
from tests.conftest import BASE, NOW
from tests.test_approvals import FakeBot, World

BEARER = "b" * 40
BOT_TOKEN = "123456789:AAH" + "x" * 32
ENV = {"MOODLE_URL": BASE, "MOODLE_TOKEN": "fake-token", "BROKER_BEARER_TOKEN": BEARER}
SUBMISSION_ENV = {**ENV, "TELEGRAM_BOT_TOKEN": BOT_TOKEN, "TELEGRAM_OWNER_ID": "4242",
                  "BROKER_INBOX": "/tmp/inbox"}


def test_submissions_need_all_three_settings_and_valid_values():
    cfg = load_config(SUBMISSION_ENV)
    assert cfg.submissions_enabled and cfg.owner_id == 4242
    assert BOT_TOKEN not in repr(cfg) and not load_config(ENV).submissions_enabled
    for change in ({"TELEGRAM_BOT_TOKEN": ""}, {"TELEGRAM_OWNER_ID": "abc"},
                   {"TELEGRAM_OWNER_ID": "0"}, {"TELEGRAM_BOT_TOKEN": "no-es-un-token"},
                   {"BROKER_INBOX": ""}):
        with pytest.raises(ValueError):
            load_config({**SUBMISSION_ENV, **change})


def test_the_runtime_has_a_poller_only_with_submissions(tmp_path):
    plain = build_runtime(load_config({**ENV, "BROKER_OUTBOX": str(tmp_path)}))
    full = build_runtime(load_config({**SUBMISSION_ENV, "BROKER_OUTBOX": str(tmp_path / "o"),
                                      "BROKER_INBOX": str(tmp_path / "in"),
                                      "BROKER_STAGING": str(tmp_path / "st")}))
    assert plain.poller is None and full.poller is not None and not full.poller.is_alive()


def make(site, monkeypatch, tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "informe.pdf").write_bytes(b"%PDF")
    world, bot = World(site, monkeypatch), FakeBot()
    approvals = Approvals(moodle=ReadOnlyMoodle(BASE, "fake-token"),
                          writer=SubmissionWriter(BASE, "fake-token"), bot=bot, owner_id=4242,
                          inbox=inbox, staging=tmp_path / "st", clock=lambda: NOW)
    return build_server(ReadOnlyMoodle(BASE, "fake-token"), Outbox(tmp_path / "out"),
                        lambda: NOW, approvals=approvals), world, bot


def call(server, name, args):
    async def run():
        async with Client(server) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            return tools, await client.call_tool(name, args)

    return asyncio.run(run())


def test_the_agent_can_prepare_and_ask_but_there_is_no_approve_tool(site, monkeypatch, tmp_path):
    server, world, bot = make(site, monkeypatch, tmp_path)
    tools, result = call(server, "moodle_prepare_submission",
                         {"uid": "assign-10", "files": ["informe.pdf"]})
    assert {"moodle_prepare_submission", "moodle_submission_request"} <= tools
    assert not [t for t in tools if "approve" in t or "confirm" in t]
    assert result.structured_content["status"] == "pending" and world.saves == []
    request_id = result.structured_content["request_id"]
    _, status = call(server, "moodle_submission_request", {"request_id": request_id})
    assert status.structured_content["status"] == "pending"


def test_prepare_errors_are_clear_and_leak_nothing(site, monkeypatch, tmp_path):
    server, _, _ = make(site, monkeypatch, tmp_path)
    _, result = call(server, "moodle_prepare_submission",
                     {"uid": "quiz-5", "files": ["informe.pdf"]})
    assert result.is_error and "cuestionarios" in result.content[0].text
    _, result = call(server, "moodle_prepare_submission",
                     {"uid": "assign-10", "files": ["../informe.pdf"]})
    assert result.is_error and "no válido" in result.content[0].text


def test_without_approvals_there_are_no_submission_tools(site, tmp_path):
    server = build_server(ReadOnlyMoodle(BASE, "fake-token"), Outbox(tmp_path), lambda: NOW)
    tools, _ = call(server, "moodle_courses", {})
    assert not [t for t in tools if "submission" in t]
```

Run: `uv run pytest tests/test_submission_tools.py -q`
Expected: FAIL (`cannot import name 'build_runtime'`).

- [ ] **Step 2: Implementar**

`config.py`: ampliar `Config` y `load_config`:

```python
@dataclass(frozen=True)
class Config:
    moodle_url: str
    moodle_token: str = field(repr=False)
    bearer_token: str = field(repr=False)
    port: int
    outbox: Path
    telegram_token: str | None = field(default=None, repr=False)
    owner_id: int | None = None
    inbox: Path | None = None
    staging: Path = Path("/var/lib/moodle-broker/staging")

    @property
    def submissions_enabled(self) -> bool:
        return None not in (self.telegram_token, self.owner_id, self.inbox)
```

Añadir `import re` y, en `load_config`, antes del `return`:

```python
    bot = env.get("TELEGRAM_BOT_TOKEN", "").strip()
    owner = env.get("TELEGRAM_OWNER_ID", "").strip()
    inbox = env.get("BROKER_INBOX", "").strip()
    if any((bot, owner, inbox)):
        if not (bot and owner and inbox):
            raise ValueError("Para las entregas hacen falta TELEGRAM_BOT_TOKEN, "
                             "TELEGRAM_OWNER_ID y BROKER_INBOX")
        if not re.fullmatch(r"\d{6,}:[A-Za-z0-9_-]{30,}", bot):
            raise ValueError("TELEGRAM_BOT_TOKEN no tiene el formato de un token de bot")
        if not owner.isdigit() or int(owner) <= 0:
            raise ValueError("TELEGRAM_OWNER_ID debe ser el id numérico de tu usuario")
    return Config(url, token, bearer, int(port), outbox,
                  bot or None, int(owner) if owner else None, Path(inbox) if inbox else None,
                  Path(env.get("BROKER_STAGING") or "/var/lib/moodle-broker/staging"))
```

(y borrar el `return Config(url, token, bearer, int(port), outbox)` anterior).

`server.py`: cambiar la firma a `build_server(moodle, outbox, clock=time.time, approvals: Approvals | None = None)`, importar `from .approvals import Approvals` y, justo antes de `return server`:

```python
    if approvals is not None:
        @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                                 idempotent_hint=False, open_world_hint=True))
        async def moodle_prepare_submission(uid: str, files: list[str],
                                            online_text: str | None = None,
                                            final: bool = True) -> dict[str, Any]:
            """Prepare the submission of an assignment (e.g. 'assign-123') from files in the
            inbox. It does NOT submit anything: the user receives the files and a summary on
            their phone and must approve there. Check moodle_submission_request afterwards.
            final=False saves a draft without sending it for grading."""
            return await run(approvals.prepare, uid, files, online_text, final)

        @server.tool(annotations=READ)
        async def moodle_submission_request(request_id: str) -> dict[str, Any]:
            """State of a prepared submission: pending, done, rejected, expired, aborted
            or failed, with a detail."""
            return await run(approvals.status, request_id)
```

y en `run`, añadir un `except TelegramError` (importar de `.telegram`) tras el de `ValueError`:

```python
        except TelegramError:
            raise ToolError("No se pudo enviar la solicitud de aprobación a Telegram.") from None
```

`__main__.py`: sustituir `build_app` y `main` por:

```python
@dataclass
class Runtime:
    app: Any
    poller: Poller | None


def build_runtime(config: Config) -> Runtime:
    moodle = ReadOnlyMoodle(config.moodle_url, config.moodle_token)
    approvals = poller = None
    if config.submissions_enabled:
        bot = Bot(config.telegram_token)
        approvals = Approvals(
            moodle=moodle, writer=SubmissionWriter(config.moodle_url, config.moodle_token),
            bot=bot, owner_id=config.owner_id, inbox=config.inbox, staging=config.staging)
        poller = Poller(bot, approvals.on_callback, approvals.expire_old)
    server = build_server(moodle, Outbox(config.outbox), approvals=approvals)
    app = server.streamable_http_app(stateless_http=True, json_response=True, host="127.0.0.1")
    return Runtime(BearerAuth(app, config.bearer_token), poller)


def build_app(config: Config):
    return build_runtime(config).app


def main() -> None:
    try:
        config = load_config(os.environ)
    except ValueError as e:
        sys.exit(f"Configuración inválida: {e}")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    runtime = build_runtime(config)
    if runtime.poller is not None:
        runtime.poller.start()
    uvicorn.run(runtime.app, host="127.0.0.1", port=config.port, log_level="warning",
                access_log=False)
```

con los imports `import logging`, `from dataclasses import dataclass`, `from typing import Any`, `from .approvals import Approvals`, `from .gateway import ReadOnlyMoodle, SubmissionWriter`, `from .telegram import Bot, Poller` (ajustar los existentes).

Añadir a `.env.example`:

```ini

# Entregas con aprobación (opcional; las tres o ninguna)
TELEGRAM_BOT_TOKEN=
TELEGRAM_OWNER_ID=
BROKER_INBOX=
# BROKER_STAGING=/var/lib/moodle-broker/staging
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q -W error && uv build`
Expected: PASS.

```bash
git add moodle_tasks tests .env.example && git commit -m "feat(broker): expose prepare and status tools for approved submissions

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Documentación, prueba con el binario y revisión

**Files:**
- Modify: `README.md`

- [ ] **Step 1: README**

Añadir a `README.md`, tras la sección `## Broker`:

```markdown
### Entregas con aprobación

Con `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID` y `BROKER_INBOX` el broker añade `moodle_prepare_submission` y `moodle_submission_request`. El agente deja los archivos en la bandeja y prepara la entrega; el dueño recibe los archivos y un resumen en el bot y toca **Aprobar** o **Rechazar**. Nada llega a Moodle sin esa pulsación: solo vale la del id del dueño, en chat privado, una vez y antes de 15 minutos. Solo tareas; los cuestionarios no.
```

- [ ] **Step 2: Prueba con el binario real (sin Moodle ni Telegram reales)**

```bash
uv run python - <<'EOF'
import os, subprocess, tempfile, time
tmp = tempfile.mkdtemp()
env = {**os.environ, "MOODLE_URL": "https://moodle.invalid", "MOODLE_TOKEN": "t" * 20,
       "BROKER_BEARER_TOKEN": "b" * 40, "BROKER_PORT": "18771", "BROKER_OUTBOX": tmp + "/o",
       "TELEGRAM_BOT_TOKEN": "123456789:AAH" + "x" * 32, "TELEGRAM_OWNER_ID": "4242",
       "BROKER_INBOX": tmp + "/in", "BROKER_STAGING": tmp + "/st"}
os.mkdir(tmp + "/in")
p = subprocess.Popen([".venv/bin/moodle-broker"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
time.sleep(2.5)
print("arrancó:", p.poll() is None)
p.terminate(); out = p.communicate(timeout=10)[0]
print("token de bot en registros:", ("AAH" + "x" * 32) in out)
EOF
```

Expected: `arrancó: True` y el token ausente de los registros (el sondeo a Telegram fallará sin red válida y debe registrarse sin el token).

- [ ] **Step 3: Verificación, commit y revisión**

```bash
uv run pytest -q -W error && uv build && git add README.md && git commit -m "docs: document approved submissions

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

Ejecutar `differential-review` (esta fase escribe en Moodle: tratarla como riesgo alto) y `/code-review`, resolver lo confirmado y escribir `docs/superpowers/reviews/2026-12-01-fase-4-review.md`. La prueba real (spec, sección 10, puntos 7 y 8) la hace Dax en la fase 5, con un bot propio y una tarea elegida por él; ninguna prueba automática entrega en la cuenta real.

---

## Autorrevisión contra el spec

| Sección 6.3 | Cobertura |
|---|---|
| 1 Validar | Task 4 `_check` (acepta, edita, tamaño, tipos, número, borrador) |
| 2 Congelar | Task 2 `freeze` |
| 3 Pedir aprobación | Task 4 `_send`, Task 3 `Bot` |
| 4 Decidir | Task 4 `on_callback` (dueño, privado, un uso, 15 min, una por tarea, límite) |
| 5 Revalidar | Task 4 `_revalidate` |
| 6 Ejecutar | Task 4 `_execute`, Task 1 `upload_files` |
| 7 Confirmar | Task 4 (`assignment_state`, fallos parciales sin reintento) |
| 6.4 Aislamiento | Fase 5 (usuario, permisos); aquí `SubmissionWriter` inaccesible a las herramientas |

Pendiente de comprobar con la EPN (fase 5): que el texto en línea con `itemid` 0 lo acepte Moodle 3.8.3 y que `editMessageText` sin teclado retire los botones.
