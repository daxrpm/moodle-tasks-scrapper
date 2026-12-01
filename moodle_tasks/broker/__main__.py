"""Run the broker: ``moodle-broker``. Reads its settings from the environment."""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from typing import Any

import uvicorn

from .approvals import Approvals
from .auth import BearerAuth
from .config import Config, load_config
from .files import Outbox
from .gateway import ReadOnlyMoodle, SubmissionWriter
from .server import build_server
from .telegram import Bot, Poller


@dataclass
class Runtime:
    app: Any
    poller: Poller | None


def build_runtime(config: Config) -> Runtime:
    moodle = ReadOnlyMoodle(config.moodle_url, config.moodle_token)
    approvals = poller = None
    if config.submissions_enabled:
        bot = Bot(config.telegram_token)
        approvals = Approvals(
            moodle=moodle, writer=SubmissionWriter(config.moodle_url, config.moodle_token),
            bot=bot, owner_id=config.owner_id, inbox=config.inbox, staging=config.staging)
        poller = Poller(bot, approvals.on_callback, approvals.expire_old)
    server = build_server(moodle, Outbox(config.outbox), approvals=approvals)
    app = server.streamable_http_app(stateless_http=True, json_response=True, host="127.0.0.1")
    return Runtime(BearerAuth(app, config.bearer_token), poller)


def build_app(config: Config):
    return build_runtime(config).app


def main() -> None:
    try:
        config = load_config(os.environ)
    except ValueError as e:
        sys.exit(f"Configuración inválida: {e}")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    runtime = build_runtime(config)
    if runtime.poller is not None:
        runtime.poller.start()
    uvicorn.run(runtime.app, host="127.0.0.1", port=config.port, log_level="warning",
                access_log=False)


if __name__ == "__main__":
    main()
