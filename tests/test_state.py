import json
import os
import threading

import pytest

from moodle_tasks.state import AlreadyRunning, MemoryState, State, StateError


def test_round_trip_and_permissions(tmp_path):
    state = State(tmp_path / "sub" / "state.json")
    with state.locked() as data:
        data["activities"]["assign-1"] = {"title": "Deber"}
    assert state.snapshot()["activities"]["assign-1"]["title"] == "Deber"
    assert oct(state.path.stat().st_mode & 0o777) == "0o600"
    assert oct(state.path.parent.stat().st_mode & 0o777) == "0o700"
    assert not list(state.path.parent.glob("*.tmp"))


def test_an_error_inside_the_block_saves_nothing(tmp_path):
    state = State(tmp_path / "state.json")
    with state.locked() as data:
        data["projects"]["1"] = {"id": "p"}
    with pytest.raises(RuntimeError):
        with state.locked() as data:
            data["projects"]["2"] = {"id": "q"}
            raise RuntimeError("boom")
    assert list(state.snapshot()["projects"]) == ["1"]


def test_snapshot_is_a_copy_and_does_not_create_the_file(tmp_path):
    state = State(tmp_path / "state.json")
    state.snapshot()["projects"]["x"] = 1
    assert not state.path.exists()


@pytest.mark.parametrize("content", ["{not json", '{"version": 2}', "[]"])
def test_unreadable_state_is_an_error_and_is_not_overwritten(tmp_path, content):
    state = State(tmp_path / "state.json")
    state.path.write_text(content)
    with pytest.raises(StateError):
        with state.locked():
            pass
    assert state.path.read_text() == content


def test_second_run_is_refused(tmp_path):
    first, second = State(tmp_path / "s.json"), State(tmp_path / "s.json")
    with first.run_lock():
        with pytest.raises(AlreadyRunning):
            with second.run_lock():
                pass
    with second.run_lock():
        pass


def test_concurrent_updates_do_not_get_lost(tmp_path):
    state = State(tmp_path / "state.json")

    def bump():
        for _ in range(25):
            with state.locked() as data:
                data["projects"]["n"] = data["projects"].get("n", 0) + 1

    threads = [threading.Thread(target=bump) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert state.snapshot()["projects"]["n"] == 75


def test_memory_state_has_the_same_shape():
    state = MemoryState()
    with state.locked() as data:
        data["activities"]["a"] = {"x": 1}
    assert state.snapshot()["activities"] == {"a": {"x": 1}}
    with state.run_lock():
        pass


def test_reading_without_changing_anything_writes_nothing(tmp_path):
    state = State(tmp_path / "state.json")
    with state.locked():
        pass
    assert not state.path.exists()
    with state.locked() as data:
        data["projects"]["1"] = {"id": "p"}
    stamp = state.path.stat().st_mtime_ns
    with state.locked():
        pass
    assert state.path.stat().st_mtime_ns == stamp
