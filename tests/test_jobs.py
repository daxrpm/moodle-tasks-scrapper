import argparse
import io

import pytest

from moodle_tasks import jobs
from moodle_tasks.jobs import JobResult, emit, load_job_config
from moodle_tasks.state import AlreadyRunning

BEARER = "b" * 40
ENV = {"BROKER_BEARER_TOKEN": BEARER, "SP_MCP_DIST": "/opt/sp/dist/main.js",
       "SP_ENV_FILE": "/home/x/sp.env"}


def run(result):
    out, err = io.StringIO(), io.StringIO()
    code = emit(result, [BEARER], out, err)
    return code, out.getvalue(), err.getvalue()


def test_silent_success_prints_no_reply_and_nothing_on_stderr():
    assert run(JobResult()) == (0, "NO_REPLY\n", "")


def test_a_message_replaces_no_reply():
    assert run(JobResult("⏰ Faltan 10 min")) == (0, "⏰ Faltan 10 min\n", "")


def test_failures_use_one_clean_stderr_line_and_leave_stdout_empty():
    code, out, err = run(JobResult(errors=[f"uno {BEARER}", "dos\nlíneas"]))
    assert (code, out) == (1, "")
    assert err.count("\n") == 1 and BEARER not in err and "uno" in err and "dos líneas" in err


def test_long_error_lines_are_cut():
    assert len(run(JobResult(errors=["x" * 2000]))[2]) < 400


def test_config_defaults_and_validation():
    cfg = load_job_config(ENV)
    assert cfg.broker_url == "http://127.0.0.1:18765/mcp" and BEARER not in repr(cfg)
    assert cfg.moodle_host == "aulasvirtuales.epn.edu.ec"
    for change in ({"BROKER_BEARER_TOKEN": "corto"}, {"BROKER_URL": "http://10.0.0.5:18765/mcp"},
                   {"BROKER_URL": "https://127.0.0.1:18765/mcp"}):
        with pytest.raises(ValueError):
            load_job_config({**ENV, **change})


@pytest.mark.parametrize("raises,expected", [
    (None, (0, "NO_REPLY\n", "")),
    (AlreadyRunning("x"), (0, "NO_REPLY\n", "")),
])
def test_run_cli_contract(monkeypatch, capsys, raises, expected):
    def fake_job(cfg, now, dry_run=False, log=None):
        if raises:
            raise raises
        return JobResult()

    monkeypatch.setattr(jobs, "sp_sync_job", fake_job)
    code = jobs.run_cli("sp-sync", argparse.Namespace(dry_run=False, verbose=False), ENV)
    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == expected


def test_run_cli_reports_bad_configuration_without_a_traceback(capsys):
    code = jobs.run_cli("remind", argparse.Namespace(test=False, verbose=False), {})
    captured = capsys.readouterr()
    assert code == 1 and captured.out == "" and "Traceback" not in captured.err
    assert captured.err.count("\n") == 1


def test_remind_test_prints_a_sample_without_touching_anything(tmp_path):
    cfg = load_job_config({**ENV, "STATE_PATH": str(tmp_path / "state.json")})
    result = jobs.remind_job(cfg, now=1_796_000_000, test=True)
    assert result.message.startswith("⏰ Faltan 60 min") and not (tmp_path / "state.json").exists()


def test_reminders_still_go_out_when_the_broker_is_unreachable(tmp_path):
    from moodle_tasks.state import State

    path = tmp_path / "state.json"
    State(path).path.parent.mkdir(exist_ok=True)
    with State(path).locked() as data:
        data["activities"]["assign-1"] = {
            "uid": "assign-1", "title": "Deber", "course": "REDES (ICCD1) G", "url": None,
            "deadline": 1_796_000_000 + 3000, "submittable": True, "removed": False}
    cfg = load_job_config({**ENV, "STATE_PATH": str(path),
                           "BROKER_URL": "http://127.0.0.1:1/mcp"})
    result = jobs.remind_job(cfg, now=1_796_000_000)
    assert result.errors == [] and "no pude verificar la entrega" in result.message


def test_grouped_errors_are_reported_by_their_real_cause(monkeypatch, capsys):
    def broken(cfg, now, dry_run=False, log=None):
        raise ExceptionGroup("unhandled errors in a TaskGroup", [ConnectionError("sin conexión")])

    monkeypatch.setattr(jobs, "sp_sync_job", broken)
    code = jobs.run_cli("sp-sync", argparse.Namespace(dry_run=False, verbose=False), ENV)
    captured = capsys.readouterr()
    assert code == 1 and captured.out == ""
    assert "ConnectionError: sin conexión" in captured.err and captured.err.count("\n") == 1


def test_remind_does_not_even_connect_when_nothing_is_due(tmp_path, monkeypatch):
    from moodle_tasks.state import State

    opened = []

    def never(*args, **kwargs):
        opened.append(args)
        raise AssertionError("no debería abrir el broker")

    monkeypatch.setattr(jobs, "broker_session", never)
    path = tmp_path / "state.json"
    with State(path).locked() as data:
        data["activities"]["assign-1"] = {
            "uid": "assign-1", "title": "Lejos", "course": "X", "url": None,
            "deadline": 1_796_000_000 + 86400, "submittable": True, "removed": False}
    cfg = load_job_config({**ENV, "STATE_PATH": str(path)})
    assert jobs.remind_job(cfg, now=1_796_000_000) == JobResult()
    assert opened == []
