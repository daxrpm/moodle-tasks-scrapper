"""Trimmed, plain-text answers for each read tool."""
from __future__ import annotations

from dataclasses import asdict

from ..activities import DAY, fetch_activities, is_pending
from ..client import Moodle
from ..text import clip, html_to_text


def _text(value: str | None) -> str:
    return clip(html_to_text(value))


def _files(items: list[dict] | None) -> list[dict]:
    return [{"filename": f.get("filename"), "url": f.get("fileurl") or f.get("url"),
             "size": f.get("filesize")} for f in items or []]


def courses(m: Moodle) -> dict:
    return {"items": [{"id": c["id"], "name": c.get("fullname"), "short": c.get("shortname"),
                       "ends": c.get("enddate") or None} for c in m.courses()]}


def activities(m: Moodle, now: int) -> dict:
    s = fetch_activities(m, now)
    return {"items": [asdict(a) for a in s.activities], "errors": s.errors,
            "courses_read": s.courses_read}


def pending(m: Moodle, now: int) -> dict:
    s = fetch_activities(m, now)
    return {"items": [asdict(a) for a in s.activities if is_pending(a, now)],
            "errors": s.errors}


def activity(m: Moodle, uid: str, now: int) -> dict:
    found = next((a for a in fetch_activities(m, now).activities if a.uid == uid), None)
    if found is None:
        raise ValueError(f"No existe la actividad {uid!r} en los cursos vigentes")
    detail = asdict(found)
    if found.kind != "assign":
        return detail
    raw = next(a for a in m.assignments([found.course_id]) if a["id"] == found.instance)
    status = m.submission_status(found.instance)
    attempt = status.get("lastattempt") or {}
    submission = attempt.get("teamsubmission") or attempt.get("submission") or {}
    feedback = status.get("feedback") or {}
    detail["attachments"] = _files(raw.get("introattachments")) + _files(raw.get("introfiles"))
    detail["submitted_files"] = [
        f for plugin in submission.get("plugins", [])
        for area in plugin.get("fileareas", []) for f in _files(area.get("files"))]
    detail["grade"] = html_to_text(feedback.get("gradefordisplay")) or None
    detail["feedback"] = _text("\n".join(
        field.get("text", "") for plugin in feedback.get("plugins", [])
        for field in plugin.get("editorfields", [])))
    return detail


def course_contents(m: Moodle, course_id: int) -> dict:
    return {"sections": [{
        "name": s.get("name"), "summary": _text(s.get("summary")),
        "modules": [{
            "name": mod.get("name"), "type": mod.get("modname"), "url": mod.get("url"),
            "description": _text(mod.get("description")),
            "files": _files(mod.get("contents")),
        } for mod in s.get("modules", [])],
    } for s in m.call("core_course_get_contents", courseid=course_id)]}


def forums(m: Moodle, course_id: int | None = None, forum_id: int | None = None,
           discussion_id: int | None = None) -> dict:
    if sum(x is not None for x in (course_id, forum_id, discussion_id)) != 1:
        raise ValueError("Indica exactamente uno: course_id, forum_id o discussion_id")
    if course_id is not None:
        res = m.call("mod_forum_get_forums_by_courses", courseids=[course_id])
        return {"forums": [{"id": f["id"], "name": f.get("name"),
                            "announcements": f.get("type") == "news"} for f in res]}
    if forum_id is not None:
        res = m.call("mod_forum_get_forum_discussions", forumid=forum_id, perpage=20)
        return {"discussions": [{
            "discussion_id": d.get("discussion"), "title": d.get("name"),
            "author": d.get("userfullname"), "modified": d.get("timemodified"),
            "message": _text(d.get("message")), "replies": d.get("numreplies"),
        } for d in res.get("discussions", [])]}
    res = m.call("mod_forum_get_discussion_posts", discussionid=discussion_id)
    return {"posts": [{
        "subject": p.get("subject"), "author": (p.get("author") or {}).get("fullname"),
        "created": p.get("timecreated"), "message": _text(p.get("message")),
        "attachments": _files(p.get("attachments")),
    } for p in res.get("posts", [])]}


def messages(m: Moodle, conversation_id: int | None = None, limit: int = 20) -> dict:
    limit = max(1, min(limit, 50))
    if conversation_id is not None:
        res = m.call("core_message_get_conversation_messages", currentuserid=m.userid,
                     convid=conversation_id, limitnum=limit, newest=True)
        names = {x.get("id"): x.get("fullname") for x in res.get("members", [])}
        return {"messages": [{"from": names.get(x.get("useridfrom")),
                              "created": x.get("timecreated"), "text": _text(x.get("text"))}
                             for x in res.get("messages", [])]}
    conversations = m.call("core_message_get_conversations", userid=m.userid, limitnum=limit)
    notices = m.call("message_popup_get_popup_notifications", useridto=m.userid,
                     newestfirst=True, limit=limit)
    return {
        "conversations": [{
            "id": c["id"], "name": c.get("name"),
            "members": [x.get("fullname") for x in c.get("members", [])],
            "unread": c.get("unreadcount") or 0,
            "last_message": _text((c.get("messages") or [{}])[0].get("text")),
        } for c in conversations.get("conversations", [])],
        "notifications": [{
            "subject": n.get("subject"), "created": n.get("timecreated"),
            "read": n.get("read"), "url": n.get("contexturl"),
            "text": _text(n.get("fullmessage") or n.get("smallmessage")),
        } for n in notices.get("notifications", [])],
    }


def grades(m: Moodle, course_id: int) -> dict:
    res = m.call("gradereport_user_get_grade_items", courseid=course_id, userid=m.userid)
    items = [i for u in res.get("usergrades", []) for i in u.get("gradeitems", [])]
    return {"items": [{
        "name": i.get("itemname") or "Total del curso", "grade": i.get("gradeformatted"),
        "max": i.get("grademax"), "percentage": i.get("percentageformatted"),
        "feedback": _text(i.get("feedback")),
    } for i in items]}


def calendar(m: Moodle, now: int, days: int = 30) -> dict:
    days = max(1, min(days, 365))
    ids = [c["id"] for c in m.courses()]
    events = m.calendar_events(ids, now - DAY, now + days * DAY)
    return {"events": [{
        "name": e.get("name"), "course_id": e.get("courseid"), "type": e.get("eventtype"),
        "start": e.get("timestart"), "description": _text(e.get("description")),
    } for e in sorted(events, key=lambda e: e.get("timestart", 0))]}
