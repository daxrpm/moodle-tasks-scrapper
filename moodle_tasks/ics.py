"""iCalendar (RFC 5545) output: VTODO for task apps, VEVENT for calendars."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from .collect import Task

PRODID = "-//moodle-tasks-scrapper//ES"


def _dt(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _esc(s: str) -> str:
    return (s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
             .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Fold lines at 75 octets as RFC 5545 requires."""
    b = line.encode()
    if len(b) <= 75:
        return line
    parts, cur = [], b""
    for ch in line:
        e = ch.encode()
        if len(cur) + len(e) > (75 if not parts else 74):
            parts.append(cur.decode())
            cur = b""
        cur += e
    parts.append(cur.decode())
    return "\r\n ".join(parts)


def component(t: Task, kind: str = "VTODO", stamp: int | None = None) -> list[str]:
    stamp = stamp or int(time.time())
    title = f"[{t.course_short}] {t.title}" if t.course_short else t.title
    desc = "\n\n".join(x for x in [t.course, t.status and f"Estado: {t.status}",
                                    t.url, t.description] if x)
    uid = t.uid if kind == "VTODO" else t.uid.replace("@", "-event@", 1)
    lines = [f"BEGIN:{kind}", f"UID:{uid}", f"DTSTAMP:{_dt(stamp)}",
             f"SUMMARY:{_esc(title)}", f"DESCRIPTION:{_esc(desc)}",
             f"URL:{t.url}", f"CATEGORIES:{_esc(t.course_short or 'Moodle')}"]
    if kind == "VTODO":
        lines.append(f"DUE:{_dt(t.due)}")
        if t.start and t.start < t.due:
            lines.append(f"DTSTART:{_dt(t.start)}")
        if t.completed:
            lines += ["STATUS:COMPLETED", "PERCENT-COMPLETE:100", f"COMPLETED:{_dt(stamp)}"]
        else:
            lines.append("STATUS:NEEDS-ACTION")
    else:
        lines += [f"DTSTART:{_dt(t.due)}", f"DTEND:{_dt(t.due)}", "TRANSP:TRANSPARENT"]
    lines.append(f"END:{kind}")
    return lines


def wrap(bodies: list[list[str]], name: str = "Moodle") -> str:
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN",
           f"X-WR-CALNAME:{_esc(name)}"]
    for b in bodies:
        out += b
    out.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in out) + "\r\n"


def to_ics(tasks: list[Task], mode: str = "todo", name: str = "Moodle") -> str:
    kinds = {"todo": ["VTODO"], "event": ["VEVENT"], "both": ["VTODO", "VEVENT"]}[mode]
    stamp = int(time.time())
    return wrap([component(t, k, stamp) for t in tasks for k in kinds], name)
