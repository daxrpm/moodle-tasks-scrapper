"""Push tasks to a CalDAV collection (Nextcloud Tasks/Calendar, Radicale, ...).

Each task is stored as ``<collection>/<uid>.ics``. Since UIDs are stable,
re-running updates items in place instead of duplicating them. Items you
mark as completed in your task app stay completed.
"""
from __future__ import annotations

import base64
import hashlib
import urllib.error
import urllib.request

from .collect import Task
from .ics import component, wrap


class CalDAV:
    def __init__(self, url: str, user: str, password: str):
        self.url = url.rstrip("/") + "/"
        tok = base64.b64encode(f"{user}:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {tok}"}

    def _req(self, method: str, href: str, body: bytes | None = None, extra=None):
        h = dict(self.headers, **(extra or {}))
        req = urllib.request.Request(self.url + href, data=body, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    @staticmethod
    def href(t: Task) -> str:
        return hashlib.sha1(t.uid.encode()).hexdigest() + ".ics"

    def push(self, tasks: list[Task], kind: str = "VTODO", log=print) -> None:
        created = updated = kept = 0
        for t in tasks:
            href = self.href(t)
            status, existing = self._req("GET", href)
            if status == 200 and "STATUS:COMPLETED" in existing and not t.completed:
                kept += 1           # user ticked it off manually; respect that
                continue
            body = wrap([component(t, kind)]).encode()
            code, msg = self._req("PUT", href, body, {"Content-Type": "text/calendar; charset=utf-8"})
            if code not in (200, 201, 204):
                log(f"  ERROR {code} al subir '{t.title}': {msg[:200]}")
                continue
            if status == 200:
                updated += 1
            else:
                created += 1
        log(f"CalDAV: {created} creadas, {updated} actualizadas, {kept} completadas a mano respetadas")
