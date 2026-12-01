"""Per-course settings (``courses.toml``) and project naming."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_SMALL = {"y", "e", "o", "u", "de", "del", "la", "las", "el", "los", "en", "a", "al",
          "para", "con", "por"}
_ROMAN = re.compile(r"(?=[IVX])X{0,3}(IX|IV|V?I{0,3})")


@dataclass(frozen=True)
class CoursesConfig:
    folder: str = "EPN"
    ignore: frozenset[int] = frozenset()
    projects: dict[int, str] = field(default_factory=dict)
    timezone: str = "America/Guayaquil"


def load_courses(path: Path | None) -> CoursesConfig:
    if path is None or not Path(path).exists():
        return CoursesConfig()
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    folder = raw.get("folder", "EPN")
    timezone = raw.get("timezone", "America/Guayaquil")
    ignore = raw.get("ignore", [])
    projects = raw.get("projects", {})
    if not isinstance(folder, str) or not folder.strip():
        raise ValueError("folder debe ser un texto no vacío")
    if not isinstance(ignore, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in ignore):
        raise ValueError("ignore debe ser una lista de ids de curso")
    if not isinstance(projects, dict) or not all(
            k.isdigit() and isinstance(v, str) and v.strip() for k, v in projects.items()):
        raise ValueError("[projects] debe asociar un id de curso con un título")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValueError(f"Zona horaria desconocida: {timezone!r}") from None
    return CoursesConfig(folder.strip(), frozenset(ignore),
                         {int(k): v.strip() for k, v in projects.items()}, timezone)


def clean_course_title(fullname: str) -> str:
    """'DATA MINING Y ML (ICCD623) GR1CC_2026-2' -> 'Data Mining y Ml'."""
    base = re.split(r"\s*\([A-Z0-9]{4,}\)", fullname, maxsplit=1)[0].strip() or fullname.strip()
    words = []
    for i, word in enumerate(base.split()):
        if _ROMAN.fullmatch(word):
            words.append(word)
        elif i > 0 and word.lower() in _SMALL:
            words.append(word.lower())
        else:
            words.append(word.capitalize())
    return " ".join(words)


def project_title(cfg: CoursesConfig, course_id: int, fullname: str) -> str:
    return cfg.projects.get(course_id) or clean_course_title(fullname)
