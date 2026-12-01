"""Deadline reminders at 60 and 10 minutes, only for work still not submitted.

Everything Moodle writes (titles, course names, links) is untrusted: the message
ends up in the conversation of an agent, so it is flattened to plain lines.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .courses_cfg import clean_course_title
from .state import State


@dataclass(frozen=True)
class Due:
    uid: str
    title: str
    course: str
    url: str | None
    deadline: int
    threshold: int
    verified: bool = True


def _threshold(remaining: int) -> int | None:
    if remaining <= 0:
        return None
    if remaining <= 600:
        return 10
    if remaining <= 3600:
        return 60
    return None


def clean_line(text: str, limit: int = 120) -> str:
    one = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def safe_url(url: str | None, host: str | None) -> str | None:
    if not url or any(ch.isspace() for ch in url):
        return None
    parts = urlsplit(url)
    return url if parts.scheme == "https" and parts.hostname == host else None


def when(deadline: int, now: int, tz: ZoneInfo) -> str:
    end, today = datetime.fromtimestamp(deadline, tz), datetime.fromtimestamp(now, tz)
    if end.date() == today.date():
        return f"Cierra {end:%H:%M}"
    return f"Cierra {end:%d/%m %H:%M}"


def render(d: Due, now: int, tz: ZoneInfo, host: str | None) -> str:
    lines = [f"⏰ Faltan {d.threshold} min — sin entregar",
             f"{clean_line(clean_course_title(d.course), 60)}: {clean_line(d.title)}",
             when(d.deadline, now, tz)]
    if not d.verified:
        lines.append("(no pude verificar la entrega)")
    if (link := safe_url(d.url, host)) is not None:
        lines.append(link)
    return "\n".join(lines)


def _submitted(broker: Any, uid: str) -> bool | None:
    # Any failure means "could not verify": it is reported in the message, not hidden.
    try:
        return broker.call("moodle_activity_status", uid=uid)["submitted"]
    except Exception:  # noqa: BLE001
        return None


def due_now(state: State, now: int) -> bool:
    """Cheap check from the local state alone: is any notice due this minute?"""
    for rec in state.snapshot()["activities"].values():
        deadline = rec.get("deadline")
        if rec.get("removed") or not rec.get("submittable") or deadline is None:
            continue
        threshold = _threshold(deadline - now)
        done = rec.get("reminders", {})
        if threshold is not None and not (
                done.get("deadline") == deadline and threshold in done.get("done", [])):
            return True
    return False


def run_reminders(*, broker: Any, state: State, now: int, tz: ZoneInfo,
                  host: str | None, budget: float = 40.0) -> str | None:
    """``budget``: seconds spent verifying; the rest are announced as unverified."""
    candidates: list[Due] = []
    with state.locked() as st:
        for rec in st["activities"].values():
            deadline = rec.get("deadline")
            if rec.get("removed") or not rec.get("submittable") or deadline is None:
                continue
            threshold = _threshold(deadline - now)
            if threshold is None:
                continue
            done = rec.get("reminders", {})
            if done.get("deadline") == deadline and threshold in done.get("done", []):
                continue
            candidates.append(Due(rec["uid"], rec.get("title", ""), rec.get("course", ""),
                                  rec.get("url"), deadline, threshold))

    to_send: list[Due] = []
    stop_at = time.monotonic() + budget
    for due in candidates:  # network outside the lock
        submitted = _submitted(broker, due.uid) if time.monotonic() < stop_at else None
        if submitted is not True:
            to_send.append(Due(**{**due.__dict__, "verified": submitted is False}))

    with state.locked() as st:
        for due in candidates:
            rec = st["activities"].get(due.uid)
            if rec is None or rec.get("deadline") != due.deadline:
                continue  # the sync moved it meanwhile; evaluate again next minute
            reminders = rec.get("reminders") or {}
            done = set(reminders.get("done", [])) if reminders.get("deadline") == due.deadline else set()
            done |= {due.threshold} | ({60} if due.threshold == 10 else set())
            rec["reminders"] = {"deadline": due.deadline, "done": sorted(done)}

    if not to_send:
        return None
    return "\n\n".join(render(d, now, tz, host) for d in to_send)


def sample_message(now: int, tz: ZoneInfo) -> str:
    sample = Due("assign-0", "Deber de ejemplo", "EJEMPLO (ICCD000) GR1CC_2026-2",
                 None, now + 3600, 60)
    return render(sample, now, tz, None)
