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
PREVIEW_CHARS = 300
TEXT_FILE = "texto-en-linea.txt"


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
    if online_text is not None and not online_text.strip():
        raise ValueError("El texto en línea está vacío")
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
        if names:
            frozen = freeze(self._inbox, names, stage)
        else:  # text only: the directory still holds the attachment sent to Dax
            stage.mkdir(mode=0o700, parents=True)
            frozen = []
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
        full_text = req.online_text is not None and len(req.online_text) > PREVIEW_CHARS
        if full_text:  # nothing may hide past a preview: Dax gets the whole text
            text_file = req.staging / TEXT_FILE
            text_file.write_text(req.online_text, encoding="utf-8")
            self._bot.send_document(self._owner, text_file, "Texto en línea completo")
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
            preview = "" if full_text else f": {clean_line(req.online_text, PREVIEW_CHARS)}"
            lines.append(f"Texto en línea ({len(req.online_text)} caracteres"
                         f"{', texto completo adjunto' if full_text else ''}){preview}")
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
