"""The only Moodle functions the broker may call. Every one of them reads."""
from __future__ import annotations

from typing import Any

from ..client import Moodle, MoodleError

READ_FUNCTIONS = frozenset({
    "core_webservice_get_site_info",
    "core_enrol_get_users_courses",
    "core_course_get_contents",
    "core_calendar_get_calendar_events",
    "mod_assign_get_assignments",
    "mod_assign_get_submission_status",
    "mod_quiz_get_quizzes_by_courses",
    "mod_quiz_get_user_quiz_attempts",
    "mod_quiz_get_user_attempts",
    "mod_forum_get_forums_by_courses",
    "mod_forum_get_forum_discussions",
    "mod_forum_get_discussion_posts",
    "core_message_get_conversations",
    "core_message_get_conversation_messages",
    "message_popup_get_popup_notifications",
    "gradereport_user_get_grade_items",
})


class ReadOnlyMoodle(Moodle):
    def call(self, function: str, **params: Any) -> Any:
        if function not in READ_FUNCTIONS:
            raise MoodleError(f"Función no permitida: {function}")
        return super().call(function, **params)
