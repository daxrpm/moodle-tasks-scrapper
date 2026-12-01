"""Run the broker: ``moodle-broker``. Reads its settings from the environment."""
from __future__ import annotations

import os
import sys

import uvicorn

from .auth import BearerAuth
from .config import Config, load_config
from .files import Outbox
from .gateway import ReadOnlyMoodle
from .server import build_server


def build_app(config: Config):
    server = build_server(
        ReadOnlyMoodle(config.moodle_url, config.moodle_token), Outbox(config.outbox))
    app = server.streamable_http_app(stateless_http=True, json_response=True, host="127.0.0.1")
    return BearerAuth(app, config.bearer_token)


def main() -> None:
    try:
        config = load_config(os.environ)
    except ValueError as e:
        sys.exit(f"Configuración inválida: {e}")
    uvicorn.run(build_app(config), host="127.0.0.1", port=config.port,
                log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
