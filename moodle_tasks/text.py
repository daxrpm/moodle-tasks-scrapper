"""Plain text from Moodle's HTML."""
from __future__ import annotations

import html
import re


def html_to_text(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def clip(s: str, limit: int = 4000) -> str:
    return s if len(s) <= limit else s[: limit - 1] + "…"
