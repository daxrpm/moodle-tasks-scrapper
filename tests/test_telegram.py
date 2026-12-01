import io
import json
import urllib.error

import pytest

from moodle_tasks.broker.telegram import Bot, Callback, Poller, TelegramError

TOKEN = "123456789:AAH" + "x" * 32


class Recorder:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, url, body, headers):
        self.calls.append((url, body, headers))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply).encode()


def ok(result):
    return {"ok": True, "result": result}


def test_send_message_with_buttons():
    rec = Recorder(ok({"message_id": 42}))
    assert Bot(TOKEN, rec).send_message(7, "hola", [("Sí", "a:1"), ("No", "r:1")]) == 42
    url, body, _ = rec.calls[0]
    payload = json.loads(body)
    assert url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert payload["chat_id"] == 7 and payload["text"] == "hola"
    assert payload["reply_markup"]["inline_keyboard"] == [[
        {"text": "Sí", "callback_data": "a:1"}, {"text": "No", "callback_data": "r:1"}]]


def test_send_document_is_multipart(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF")
    rec = Recorder(ok({"message_id": 9}))
    assert Bot(TOKEN, rec).send_document(7, tmp_path / "a.pdf", "1/1") == 9
    _, body, headers = rec.calls[0]
    assert headers["Content-Type"].startswith("multipart/form-data")
    assert b'name="chat_id"' in body and b'filename="a.pdf"' in body and b"%PDF" in body


def test_edit_and_answer():
    rec = Recorder(ok({}), ok(True))
    bot = Bot(TOKEN, rec)
    bot.edit_message(7, 42, "listo")
    bot.answer_callback("cb1", "ok")
    assert json.loads(rec.calls[0][1]) == {"chat_id": 7, "message_id": 42, "text": "listo"}
    assert json.loads(rec.calls[1][1])["callback_query_id"] == "cb1"


def test_errors_never_carry_the_token():
    rec = Recorder({"ok": False, "description": "Forbidden: bot was blocked"},
                   OSError(f"fallo con https://api.telegram.org/bot{TOKEN}/x"))
    bot = Bot(TOKEN, rec)
    with pytest.raises(TelegramError, match="blocked"):
        bot.send_message(7, "x")
    with pytest.raises(TelegramError) as info:
        bot.send_message(7, "x")
    assert TOKEN not in str(info.value) and "OSError" in str(info.value)


def test_http_errors_are_read_as_telegram_errors():
    body = io.BytesIO(b'{"ok": false, "description": "Bad Request: chat not found"}')
    rec = Recorder(urllib.error.HTTPError("u", 400, "bad", {}, body))
    with pytest.raises(TelegramError, match="chat not found"):
        Bot(TOKEN, rec).send_message(7, "x")


def test_get_updates_keeps_only_callbacks_and_advances_the_offset():
    rec = Recorder(ok([
        {"update_id": 10, "message": {"text": "hola"}},
        {"update_id": 11, "callback_query": {
            "id": "c1", "from": {"id": 7}, "data": "a:abc",
            "message": {"message_id": 42, "chat": {"id": 7, "type": "private"}}}},
    ]))
    callbacks, offset = Bot(TOKEN, rec).get_updates(5)
    assert offset == 12
    assert callbacks == [Callback("c1", 7, 7, "private", 42, "a:abc")]
    payload = json.loads(rec.calls[0][1])
    assert payload["offset"] == 5 and payload["allowed_updates"] == ["callback_query"]


class FakeBot:
    def __init__(self):
        self.polls = 0

    def get_updates(self, offset):
        self.polls += 1
        if self.polls == 1:
            raise TelegramError("sin red")
        return [Callback("c", 1, 1, "private", 2, "a:x")], 5


def test_poller_survives_errors_and_hands_callbacks_over():
    seen, ticks, pauses = [], [], []
    poller = Poller(FakeBot(), lambda cb: (seen.append(cb), poller.stop()),
                    lambda: ticks.append(1), pause=pauses.append)
    poller.start()
    poller.join(5)
    assert [cb.data for cb in seen] == ["a:x"] and pauses == [5] and ticks


def test_a_failing_handler_does_not_kill_the_poller():
    calls = []

    def handler(cb):
        calls.append(cb)
        if len(calls) == 1:
            raise RuntimeError("bug")
        poller.stop()

    class Bot2:
        def get_updates(self, offset):
            return [Callback("c", 1, 1, "private", 2, "x")], 1

    poller = Poller(Bot2(), handler, lambda: None, pause=lambda s: None)
    poller.start()
    poller.join(5)
    assert len(calls) == 2
