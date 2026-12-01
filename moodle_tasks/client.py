"""Minimal client for Moodle's mobile web-service API (REST + JSON).

The mobile service (``moodle_mobile_app``) is enabled on most Moodle sites
because the official Moodle app depends on it, so no admin-issued API access
is needed: a normal student account can obtain a token.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

USER_AGENT = "MoodleMobile"  # some sites only allow the mobile service to the app UA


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
    try:
        return json.loads(body)
    except json.JSONDecodeError as e:
        raise MoodleError(f"Respuesta no JSON de {url}: {body[:200]}") from e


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
