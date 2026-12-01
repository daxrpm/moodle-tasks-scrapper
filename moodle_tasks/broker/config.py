"""Configuration, validated before anything listens."""
from __future__ import annotations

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


def load_config(env: Mapping[str, str]) -> Config:
    url = env.get("MOODLE_URL", "").strip().rstrip("/")
    token = env.get("MOODLE_TOKEN", "").strip()
    bearer = env.get("BROKER_BEARER_TOKEN", "").strip()
    port = env.get("BROKER_PORT", "8765").strip()
    if not url.startswith("https://"):
        raise ValueError("MOODLE_URL debe empezar por https://")
    if not token:
        raise ValueError("Falta MOODLE_TOKEN")
    if len(bearer) < 32:
        raise ValueError("BROKER_BEARER_TOKEN necesita al menos 32 caracteres")
    if not port.isdigit() or not 1024 <= int(port) <= 65535:
        raise ValueError("BROKER_PORT debe estar entre 1024 y 65535")
    outbox = Path(env.get("BROKER_OUTBOX", "/var/spool/moodle-broker/outbox"))
    return Config(url, token, bearer, int(port), outbox)
