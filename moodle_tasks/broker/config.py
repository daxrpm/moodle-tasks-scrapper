"""Configuration, validated before anything listens."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Config:
    moodle_url: str
    moodle_token: str = field(repr=False)
    bearer_token: str = field(repr=False)
    port: int
    outbox: Path
    telegram_token: str | None = field(default=None, repr=False)
    owner_id: int | None = None
    inbox: Path | None = None
    staging: Path = Path("/var/lib/moodle-broker/staging")

    @property
    def submissions_enabled(self) -> bool:
        return None not in (self.telegram_token, self.owner_id, self.inbox)


def load_config(env: Mapping[str, str]) -> Config:
    url = env.get("MOODLE_URL", "").strip().rstrip("/")
    token = env.get("MOODLE_TOKEN", "").strip()
    bearer = env.get("BROKER_BEARER_TOKEN", "").strip()
    port = env.get("BROKER_PORT", "18765").strip()
    if not url.startswith("https://"):
        raise ValueError("MOODLE_URL debe empezar por https://")
    if not token:
        raise ValueError("Falta MOODLE_TOKEN")
    if len(bearer) < 32:
        raise ValueError("BROKER_BEARER_TOKEN necesita al menos 32 caracteres")
    if not port.isdigit() or not 1024 <= int(port) <= 65535:
        raise ValueError("BROKER_PORT debe estar entre 1024 y 65535")
    outbox = Path(env.get("BROKER_OUTBOX", "/var/spool/moodle-broker/outbox"))
    bot = env.get("TELEGRAM_BOT_TOKEN", "").strip()
    owner = env.get("TELEGRAM_OWNER_ID", "").strip()
    inbox = env.get("BROKER_INBOX", "").strip()
    if any((bot, owner, inbox)):
        if not (bot and owner and inbox):
            raise ValueError("Para las entregas hacen falta TELEGRAM_BOT_TOKEN, "
                             "TELEGRAM_OWNER_ID y BROKER_INBOX")
        if not re.fullmatch(r"\d{6,}:[A-Za-z0-9_-]{30,}", bot):
            raise ValueError("TELEGRAM_BOT_TOKEN no tiene el formato de un token de bot")
        if not owner.isdigit() or int(owner) <= 0:
            raise ValueError("TELEGRAM_OWNER_ID debe ser el id numérico de tu usuario")
    return Config(url, token, bearer, int(port), outbox,
                  bot or None, int(owner) if owner else None, Path(inbox) if inbox else None,
                  Path(env.get("BROKER_STAGING") or "/var/lib/moodle-broker/staging"))
