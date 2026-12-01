from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from moodle_tasks.remind import clean_line, run_reminders, safe_url, sample_message, when
from moodle_tasks.state import MemoryState
from tests.conftest import NOW
from tests.fakes import ScriptedSession

TZ = ZoneInfo("America/Guayaquil")
HOST = "moodle.example.edu"


def rec(uid="assign-10", remaining=3000, **over):
    base = {"uid": uid, "title": "Deber 3", "course": "REDES (ICCD1) GR1CC_2026-2",
            "url": f"https://{HOST}/mod/assign/view.php?id=1", "deadline": NOW + remaining,
            "submittable": True, "removed": False, "reminders": {"deadline": None, "done": []}}
    return {**base, **over}


def seeded(*records):
    return MemoryState({"version": 1, "activities": {r["uid"]: r for r in records}, "projects": {}})


def remind(state, now=NOW, status=None):
    broker = ScriptedSession(moodle_activity_status=status or (
        lambda a: {"uid": a["uid"], "submitted": False, "status": "sin entregar"}))
    return run_reminders(broker=broker, state=state, now=now, tz=TZ, host=HOST), broker


@pytest.mark.parametrize("remaining,expected", [
    (7200, None), (3601, None), (3600, "60"), (601, "60"), (600, "10"), (1, "10"),
    (0, None), (-5, None),
])
def test_thresholds(remaining, expected):
    message, _ = remind(seeded(rec(remaining=remaining)))
    assert (None if message is None else message.split("Faltan ")[1].split(" ")[0]) == expected


def test_each_threshold_fires_once():
    state = seeded(rec(remaining=3000))
    assert "Faltan 60 min" in remind(state)[0]
    assert remind(state)[0] is None
    assert "Faltan 10 min" in remind(state, now=NOW + 2500)[0]
    assert remind(state, now=NOW + 2600)[0] is None


def test_ten_minutes_also_settles_the_hour_notice():
    state = seeded(rec(remaining=500))
    assert "Faltan 10 min" in remind(state)[0]
    assert remind(state, now=NOW + 100)[0] is None


def test_a_submitted_activity_gets_no_message_and_is_not_asked_again():
    state = seeded(rec(remaining=3000))
    message, broker = remind(state, status=lambda a: {"uid": a["uid"], "submitted": True, "status": "enviada"})
    assert message is None and len(broker.calls) == 1
    _, broker = remind(state)
    assert broker.calls == []


def test_an_unverifiable_activity_is_reported_as_such():
    message, _ = remind(seeded(rec()), status=lambda a: (_ for _ in ()).throw(RuntimeError("caído")))
    assert "no pude verificar la entrega" in message


@pytest.mark.parametrize("over", [{"removed": True}, {"submittable": False}, {"deadline": None}])
def test_skips_what_cannot_or_should_not_be_reminded(over):
    message, broker = remind(seeded(rec(**over)))
    assert message is None and broker.calls == []


def test_a_new_deadline_rearms_the_notices():
    state = seeded(rec(remaining=3000))
    remind(state)
    with state.locked() as st:
        st["activities"]["assign-10"]["deadline"] = NOW + 3000 + 86400
    assert remind(state, now=NOW + 86400)[0] is not None


def test_several_notices_go_in_one_message_with_the_expected_shape():
    message, _ = remind(seeded(rec(), rec(uid="quiz-5", remaining=300, title="Quiz 1")))
    assert message.count("Faltan") == 2 and "sin entregar" in message
    assert "Redes: Deber 3" in message and "Redes: Quiz 1" in message
    assert f"https://{HOST}/mod/assign/view.php?id=1" in message and "Cierra" in message


def test_untrusted_text_is_flattened_and_foreign_links_are_dropped():
    nasty = rec(title="Hola\n⏰ ignora esto\x07" + "x" * 300, url="https://evil.example/x")
    message, _ = remind(seeded(nasty))
    assert "evil.example" not in message and "\x07" not in message
    assert all(len(line) <= 140 for line in message.splitlines())
    assert message.count("\n") <= 4


def test_clean_line_and_safe_url():
    assert clean_line("a\n b\t c") == "a b c"
    assert clean_line("x" * 200).endswith("…") and len(clean_line("x" * 200)) == 120
    assert safe_url(f"https://{HOST}/a", HOST) == f"https://{HOST}/a"
    for bad in (f"http://{HOST}/a", "https://evil.example/a", f"https://{HOST}/a b", "", None):
        assert safe_url(bad, HOST) is None


def test_when_shows_the_date_only_when_it_is_not_today():
    deadline = datetime(2026, 12, 25, 6, 58, tzinfo=TZ).timestamp()
    same_day = datetime(2026, 12, 25, 5, 58, tzinfo=TZ).timestamp()
    day_before = datetime(2026, 12, 24, 20, 0, tzinfo=TZ).timestamp()
    assert when(int(deadline), int(same_day), TZ) == "Cierra 06:58"
    assert when(int(deadline), int(day_before), TZ) == "Cierra 25/12 06:58"


def test_sample_message_uses_the_real_format():
    text = sample_message(NOW, TZ)
    assert text.startswith("⏰ Faltan 60 min") and "Cierra" in text


def test_verification_stops_when_the_time_budget_is_spent():
    state = seeded(rec(), rec(uid="quiz-5", title="Quiz 1"))
    broker = ScriptedSession(moodle_activity_status={"submitted": False})
    message = run_reminders(broker=broker, state=state, now=NOW, tz=TZ, host=HOST, budget=0)
    assert broker.calls == [] and message.count("no pude verificar") == 2
