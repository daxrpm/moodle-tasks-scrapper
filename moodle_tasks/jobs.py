"""The commands OpenClaw runs, and their output contract.

Success with nothing to say: stdout ``NO_REPLY``, stderr empty, exit 0.
Notices: only the message on stdout. Failure: stdout empty, one line on
stderr without secrets, exit 1.
"""
from __future__ import annotations

import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .courses_cfg import load_courses
from .mcp_client import ToolFailure, broker_session, sp_session
from .remind import due_now, run_reminders, sample_message
from .sp import DryRunSP, SuperProductivity
from .state import AlreadyRunning, MemoryState, State, StateError
from .sync import run_sync

NO_REPLY = "NO_REPLY"


@dataclass(frozen=True)
class JobConfig:
    broker_url: str
    bearer: str = field(repr=False)
    state_path: Path
    courses_path: Path
    sp_dist: str | None
    sp_env_file: str | None
    moodle_host: str


@dataclass
class JobResult:
    message: str | None = None
    errors: list[str] = field(default_factory=list)


def load_job_config(env: Mapping[str, str]) -> JobConfig:
    bearer = env.get("BROKER_BEARER_TOKEN", "").strip()
    url = (env.get("BROKER_URL") or "http://127.0.0.1:18765/mcp").strip()
    if len(bearer) < 32:
        raise ValueError("BROKER_BEARER_TOKEN necesita al menos 32 caracteres")
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("BROKER_URL debe ser http://127.0.0.1:<puerto>/mcp: el broker es local")
    return JobConfig(
        broker_url=url, bearer=bearer,
        state_path=Path(env.get("STATE_PATH") or "~/.local/state/moodle-tasks/state.json").expanduser(),
        courses_path=Path(env.get("COURSES_TOML") or "~/.config/moodle-tasks/courses.toml").expanduser(),
        sp_dist=env.get("SP_MCP_DIST") or None, sp_env_file=env.get("SP_ENV_FILE") or None,
        moodle_host=urlsplit(env.get("MOODLE_URL") or "https://aulasvirtuales.epn.edu.ec").hostname or "")


def emit(result: JobResult, secrets: list[str], out: TextIO, err: TextIO) -> int:
    if result.errors:
        line = " | ".join(" ".join(e.split()) for e in result.errors)
        for secret in secrets:
            line = line.replace(secret, "***")
        err.write(line[:300] + "\n")
        return 1
    out.write((result.message or NO_REPLY) + "\n")
    return 0


class _NoBroker:
    """Stands in when the broker cannot be reached: every check fails."""

    def call(self, tool: str, **arguments: Any) -> Any:
        raise ToolFailure(tool, "UNAVAILABLE", "broker no disponible", retryable=True)


def sp_sync_job(cfg: JobConfig, now: int, dry_run: bool = False,
                log: Callable[[str], None] = lambda s: None) -> JobResult:
    courses = load_courses(cfg.courses_path)
    tz = ZoneInfo(courses.timezone)
    if dry_run:
        state = MemoryState(State(cfg.state_path).snapshot() if cfg.state_path.exists() else None)
        sp: Any = DryRunSP()
        with broker_session(cfg.broker_url, cfg.bearer) as broker:
            report = run_sync(broker=broker, sp=sp, state=state, cfg=courses, tz=tz, now=now,
                              pause=lambda s: None, log=log)
        return JobResult("\n".join(sp.actions) or "Nada que hacer", report.errors)
    if not (cfg.sp_dist and cfg.sp_env_file):
        raise ValueError("Faltan SP_MCP_DIST y SP_ENV_FILE")
    state = State(cfg.state_path)
    with state.run_lock():
        with broker_session(cfg.broker_url, cfg.bearer) as broker, \
                sp_session(cfg.sp_dist, cfg.sp_env_file) as sp_mcp:
            report = run_sync(broker=broker, sp=SuperProductivity(sp_mcp), state=state,
                              cfg=courses, tz=tz, now=now, log=log)
    log(f"creadas={report.created} adoptadas={report.adopted} fechas={report.updated} "
        f"completadas={report.completed} reabiertas={report.reopened}")
    return JobResult(None, report.errors)


def remind_job(cfg: JobConfig, now: int, test: bool = False) -> JobResult:
    tz = ZoneInfo(load_courses(cfg.courses_path).timezone)
    if test:
        return JobResult(sample_message(now, tz))
    state = State(cfg.state_path)
    if not due_now(state, now):  # the common case: no connection needed
        return JobResult()
    try:
        with broker_session(cfg.broker_url, cfg.bearer, timeout=15) as broker:
            return JobResult(run_reminders(broker=broker, state=state, now=now, tz=tz,
                                           host=cfg.moodle_host))
    except StateError:
        raise
    except Exception:  # noqa: BLE001 - the broker is down: warn anyway, unverified
        return JobResult(run_reminders(broker=_NoBroker(), state=state, now=now, tz=tz,
                                       host=cfg.moodle_host))


def courses_job(cfg: JobConfig) -> JobResult:
    with broker_session(cfg.broker_url, cfg.bearer) as broker:
        items = broker.call("moodle_courses")["items"]
    return JobResult("\n".join(f"{c['id']}  {c['name']}" for c in items))


def run_cli(cmd: str, args: Any, env: Mapping[str, str]) -> int:
    verbose = getattr(args, "verbose", False)
    log: Callable[[str], None] = (lambda s: print(s, file=sys.stderr)) if verbose else (lambda s: None)
    secrets = [env.get("BROKER_BEARER_TOKEN", "")]
    try:
        cfg = load_job_config(env)
        now = int(time.time())
        if cmd == "sp-sync":
            result = sp_sync_job(cfg, now, dry_run=args.dry_run, log=log)
        elif cmd == "remind":
            result = remind_job(cfg, now, test=args.test)
        else:
            result = courses_job(cfg)
    except AlreadyRunning:
        result = JobResult()  # another run is in progress: nothing to report
    except (ValueError, StateError, ToolFailure, OSError) as e:
        result = JobResult(errors=[f"{type(e).__name__}: {e}"])
    except Exception as e:  # noqa: BLE001 - a job must end in one clean line, never a traceback
        while isinstance(e, BaseExceptionGroup) and e.exceptions:  # report the real cause
            e = e.exceptions[0]
        result = JobResult(errors=[f"{type(e).__name__}: {e}"])
    return emit(result, [s for s in secrets if s], sys.stdout, sys.stderr)
