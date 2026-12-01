"""Minimal client for Moodle's mobile web-service API (REST + JSON).

The mobile service (``moodle_mobile_app``) is enabled on most Moodle sites
because the official Moodle app depends on it, so no admin-issued API access
is needed: a normal student account can obtain a token.
"""
from __future__ import annotations

import http.client
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "MoodleMobile"  # some sites only allow the mobile service to the app UA


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect could carry the token somewhere else


_open = urllib.request.build_opener(_NoRedirect).open


class MoodleError(RuntimeError):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(f"{message} ({code})" if code else message)
        self.code = code


def _flatten(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    """Encode nested params the way Moodle expects: a[b][0]=x."""
    out: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for k, v in value.items():
            out += _flatten(v, f"{prefix}[{k}]" if prefix else str(k))
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            out += _flatten(v, f"{prefix}[{i}]")
    elif isinstance(value, bool):
        out.append((prefix, "1" if value else "0"))
    elif value is not None:
        out.append((prefix, str(value)))
    return out


def _post(url: str, params: list[tuple[str, str]], timeout: int = 60) -> Any:
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise MoodleError(f"HTTP {e.code} en {url}") from e
    except urllib.error.URLError as e:
        raise MoodleError(f"Sin conexión con {url}: {e.reason}") from e
    except (OSError, http.client.HTTPException) as e:  # timeouts and cuts mid-read
        raise MoodleError(f"Sin conexión con {url}: {e}") from e
    try:
        return json.loads(body)
    except json.JSONDecodeError as e:
        raise MoodleError(f"Respuesta no JSON de {url}: {body[:200]}") from e


def _raise_if_error(chunk: bytes) -> None:
    try:
        body = json.loads(chunk)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return  # a real JSON-typed file larger than one chunk
    if isinstance(body, dict) and "errorcode" in body:
        raise MoodleError(body.get("error", "error"), body["errorcode"])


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


class Moodle:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._site_info: dict | None = None

    # ---- auth -----------------------------------------------------------
    @staticmethod
    def get_token(base_url: str, username: str, password: str,
                  service: str = "moodle_mobile_app") -> str:
        res = _post(f"{base_url.rstrip('/')}/login/token.php",
                    [("username", username), ("password", password), ("service", service)])
        if "token" not in res:
            raise MoodleError(res.get("error", "login fallido"), res.get("errorcode"))
        return res["token"]

    # ---- generic call ---------------------------------------------------
    def call(self, function: str, **params: Any) -> Any:
        q = [("wstoken", self.token), ("wsfunction", function),
             ("moodlewsrestformat", "json")] + _flatten(params)
        res = _post(f"{self.base_url}/webservice/rest/server.php", q)
        if isinstance(res, dict) and "exception" in res:
            raise MoodleError(res.get("message", "error"), res.get("errorcode"))
        return res

    # ---- helpers --------------------------------------------------------
    @property
    def site_info(self) -> dict:
        if self._site_info is None:
            self._site_info = self.call("core_webservice_get_site_info")
        return self._site_info

    @property
    def userid(self) -> int:
        return int(self.site_info["userid"])

    def has_function(self, name: str) -> bool:
        return any(f["name"] == name for f in self.site_info.get("functions", []))

    def courses(self) -> list[dict]:
        return self.call("core_enrol_get_users_courses", userid=self.userid)

    def calendar_events(self, course_ids: list[int], timestart: int, timeend: int) -> list[dict]:
        res = self.call("core_calendar_get_calendar_events",
                        events={"courseids": course_ids},
                        options={"userevents": 1, "siteevents": 1,
                                 "timestart": timestart, "timeend": timeend})
        return res.get("events", [])

    def action_events(self, timesortfrom: int) -> list[dict]:
        """Pending, actionable items (what the dashboard 'Timeline' shows)."""
        events: list[dict] = []
        after = None
        while True:
            params: dict[str, Any] = {"timesortfrom": timesortfrom, "limitnum": 50}
            if after:
                params["aftereventid"] = after
            batch = self.call("core_calendar_get_action_events_by_timesort", **params)
            evs = batch.get("events", [])
            events += evs
            if len(evs) < 50:
                return events
            after = batch.get("lastid") or evs[-1]["id"]

    def assignments(self, course_ids: list[int]) -> list[dict]:
        res = self.call("mod_assign_get_assignments", courseids=course_ids)
        out = []
        for c in res.get("courses", []):
            for a in c.get("assignments", []):
                a["_course"] = c
                out.append(a)
        return out

    def submission_status(self, assignid: int) -> dict:
        return self.call("mod_assign_get_submission_status", assignid=assignid)

    def quizzes(self, course_ids: list[int]) -> list[dict]:
        return self.call("mod_quiz_get_quizzes_by_courses",
                         courseids=course_ids).get("quizzes", [])

    # ---- files ----------------------------------------------------------
    def _file_url(self, url: str) -> str:
        base, parts = urllib.parse.urlsplit(self.base_url), urllib.parse.urlsplit(url)
        if (parts.scheme, parts.netloc.lower()) != (base.scheme, base.netloc.lower()):
            raise MoodleError("La URL no pertenece al Moodle configurado")
        root = base.path.rstrip("/")
        for prefix in (f"{root}/webservice/pluginfile.php/", f"{root}/pluginfile.php/"):
            if parts.path.startswith(prefix):
                rest = parts.path[len(prefix):]
                break
        else:
            raise MoodleError("La URL no es un archivo de Moodle")
        decoded = urllib.parse.unquote(rest)
        if "\\" in decoded or any(p in ("", ".", "..") for p in decoded.split("/")):
            raise MoodleError("Ruta de archivo no válida")
        query = urllib.parse.urlencode([
            (k, v) for k, v in urllib.parse.parse_qsl(parts.query)
            if k.lower() not in ("token", "wstoken")])
        return urllib.parse.urlunsplit(
            (base.scheme, base.netloc, f"{root}/webservice/pluginfile.php/{rest}", query, ""))

    def download(self, url: str, destination: Path, max_bytes: int) -> int:
        request = urllib.request.Request(
            self._file_url(url), data=urllib.parse.urlencode({"token": self.token}).encode(),
            headers={"User-Agent": USER_AGENT})
        size = 0
        try:
            with _open(request, timeout=60) as response, destination.open("xb") as out:
                is_json = "application/json" in response.headers.get("Content-Type", "")
                expected = response.headers.get("Content-Length", "")
                while chunk := response.read(65536):
                    if is_json and size == 0:
                        _raise_if_error(chunk)
                    size += len(chunk)
                    if size > max_bytes:
                        raise MoodleError(f"El archivo supera {max_bytes} bytes")
                    out.write(chunk)
                if expected.isdigit() and size != int(expected):
                    raise MoodleError("Descarga incompleta")
        except urllib.error.HTTPError as e:
            raise MoodleError(f"HTTP {e.code} al descargar el archivo") from e
        except urllib.error.URLError as e:
            raise MoodleError(f"No se pudo descargar el archivo: {e.reason}") from e
        except (OSError, http.client.HTTPException) as e:
            raise MoodleError(f"No se pudo descargar el archivo: {e}") from e
        return size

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
