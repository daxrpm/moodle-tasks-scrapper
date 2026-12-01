"""The approval bot: a few Bot API calls and a polling loop.

Errors never include the request URL, which carries the bot token.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..client import encode_multipart

log = logging.getLogger("moodle_tasks.broker.telegram")
Transport = Callable[[str, bytes, dict[str, str]], bytes]


class TelegramError(RuntimeError):
    pass


@dataclass(frozen=True)
class Callback:
    id: str
    user_id: int
    chat_id: int
    chat_type: str
    message_id: int
    data: str


def _post(url: str, body: bytes, headers: dict[str, str]) -> bytes:
    request = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


class Bot:
    def __init__(self, token: str, request: Transport = _post):
        self._token = token
        self._request = request

    def _call(self, method: str, payload: dict[str, Any],
              files: list[tuple[str, str, bytes]] | None = None) -> Any:
        url = f"https://api.telegram.org/bot{self._token}/{method}"
        if files:
            body, content_type = encode_multipart({k: str(v) for k, v in payload.items()}, files)
            headers = {"Content-Type": content_type}
        else:
            body, headers = json.dumps(payload).encode(), {"Content-Type": "application/json"}
        try:
            raw = self._request(url, body, headers)
        except urllib.error.HTTPError as e:
            try:
                raw = e.read()  # Telegram explains 4xx errors in JSON
            finally:
                e.close()
        except Exception as e:  # noqa: BLE001 - its text may contain the URL, and the token
            raise TelegramError(f"{method}: {type(e).__name__}") from None
        try:
            data = json.loads(raw)
        except ValueError:
            raise TelegramError(f"{method}: respuesta no válida") from None
        if not data.get("ok"):
            raise TelegramError(f"{method}: {str(data.get('description', 'error'))[:120]}")
        return data["result"]

    def send_message(self, chat_id: int, text: str,
                     buttons: list[tuple[str, str]] | None = None) -> int:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4000]}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": [
                [{"text": label, "callback_data": data} for label, data in buttons]]}
        return self._call("sendMessage", payload)["message_id"]

    def send_document(self, chat_id: int, path: Path, caption: str) -> int:
        return self._call("sendDocument", {"chat_id": chat_id, "caption": caption[:900]},
                          [("document", path.name, path.read_bytes())])["message_id"]

    def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        """Without reply_markup, which also removes the buttons."""
        self._call("editMessageText",
                   {"chat_id": chat_id, "message_id": message_id, "text": text[:4000]})

    def answer_callback(self, callback_id: str, text: str) -> None:
        self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})

    def get_updates(self, offset: int | None, timeout: int = 25) -> tuple[list[Callback], int | None]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        callbacks, next_offset = [], offset
        for update in self._call("getUpdates", payload):
            next_offset = update["update_id"] + 1
            query = update.get("callback_query")
            if not query:
                continue
            message = query.get("message") or {}
            chat = message.get("chat") or {}
            callbacks.append(Callback(
                query["id"], query["from"]["id"], chat.get("id", 0), chat.get("type", ""),
                message.get("message_id", 0), query.get("data", "")))
        return callbacks, next_offset


class Poller(threading.Thread):
    """Long-polls for button presses; nothing a handler does can stop the loop."""

    def __init__(self, bot: Any, handler: Callable[[Callback], None],
                 tick: Callable[[], None], pause: Callable[[float], None] = time.sleep):
        super().__init__(daemon=True, name="telegram-poller")
        self._bot, self._handler, self._tick, self._pause = bot, handler, tick, pause
        self._stopped = threading.Event()

    def stop(self) -> None:
        self._stopped.set()

    def run(self) -> None:
        offset: int | None = None
        while not self._stopped.is_set():
            try:
                callbacks, offset = self._bot.get_updates(offset)
            except TelegramError as e:
                log.warning("Telegram no responde: %s", e)
                self._pause(5)
                continue
            for callback in callbacks:
                try:
                    self._handler(callback)
                except Exception:  # noqa: BLE001 - one bad press must not end the loop
                    log.exception("Error al procesar una pulsación")
            try:
                self._tick()
            except Exception:  # noqa: BLE001
                log.exception("Error al caducar solicitudes")
