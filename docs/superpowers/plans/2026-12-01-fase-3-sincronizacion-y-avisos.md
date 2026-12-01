# Sincronización con Super Productivity y avisos — Plan de implementación (fase 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dos comandos sin LLM: `sp-sync` lleva las actividades de Moodle a Super Productivity y `remind` avisa 60 y 10 minutos antes de lo no entregado.

**Architecture:** Ambos piden datos al broker de la fase 2 por MCP/HTTP. `sp-sync` escribe en Super Productivity por su MCP (stdio) y guarda un estado local; `remind` solo lee ese estado y pregunta al broker. La lógica es síncrona y recibe sus dependencias, por lo que los tests usan falsos en memoria.

**Tech Stack:** Python >= 3.11, SDK `mcp` 2.3 (cliente), `tomllib` y `zoneinfo` de la librería estándar, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-moodle-sp-sync-design.md` (secciones 3, 4, 5 y 12). Depende de las fases 1 (desplegada) y 2.

## Global Constraints

- Repo: `/home/daxrpm/Desktop/Projects/moodle-tasks-scrapper`. Rama `feat/sync-avisos`, creada desde `feat/broker-lectura` (la fase 2 aún no está fusionada). Sin push sin orden de Dax.
- Sin dependencias nuevas; `requires-python = ">=3.11"`.
- Salida de los comandos para OpenClaw: éxito sin mensaje → stdout `NO_REPLY`, stderr vacío, código 0; con avisos → solo el mensaje; fallo → stdout vacío, una línea en stderr sin secretos, código 1.
- El broker se usa solo en `127.0.0.1` (la clave Bearer nunca viaja por la red).
- Una actividad entra en Super Productivity **solo cuando abre** (decisión de Dax, 2026-12-01).
- Título y notas de una tarea existente no se sobrescriben; una casilla marcada a mano no se revierte.
- El archivo de estado es 0600 y se escribe de forma atómica.
- Ningún secreto en repo, tests, registros ni mensajes. No leer ni imprimir `.env`.
- Cada commit termina con `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

Fuera de esta fase: crear los trabajos en OpenClaw, instalar el broker y las entregas (fases 4 y 5).

## Hechos comprobados el 2026-12-01

- El MCP de Super Productivity (desplegado) expone `sp_list_projects`, `sp_create_project {folder}`, `sp_list_tasks`, `sp_create_task {deadlineAt}`, `sp_set_deadline`, `sp_complete_task`. Sus respuestas llegan como texto JSON (sin `structured_content`); los errores, como `{"error","code","retryable"}`. Códigos: `NOT_FOUND`, `REMOTE_ACCESS_ERROR` y `CONCURRENCY_ERROR` (reintentables), `VALIDATION_ERROR`, entre otros.
- El broker de Python devuelve `structured_content` (dict) y sus errores llegan como `Error executing tool <nombre>: <mensaje>`.
- Un `Client` del SDK vive bien en un hilo propio con su bucle de eventos; con `StdioServerParameters(command="node", args=[dist/main.js], env=...)` abrió el MCP real y devolvió sus errores en 2 s.
- En la línea de tiempo de Moodle, `instance` es el id del módulo, no el de la actividad: no se usa para consultar.
- Nombres reales de curso: `INGENIERÍA DE SOFTWARE II (ICCD632) GR1CC_2026-2`; en Super Productivity ya existe `EPN` con `Compu Distribuida`.

## File Structure

| Archivo | Responsabilidad |
|---|---|
| `moodle_tasks/activities.py` | Añade `enters_task` |
| `moodle_tasks/state.py` (nuevo) | Estado JSON con candado y escritura atómica |
| `moodle_tasks/courses_cfg.py` (nuevo) | `courses.toml` y títulos de proyecto |
| `moodle_tasks/mcp_client.py` (nuevo) | Sesión MCP síncrona sobre el SDK |
| `moodle_tasks/sp.py` (nuevo) | Operaciones de Super Productivity |
| `moodle_tasks/sync.py` (nuevo) | Conciliación Moodle → Super Productivity |
| `moodle_tasks/remind.py` (nuevo) | Decisión, verificación y texto de avisos |
| `moodle_tasks/jobs.py` (nuevo) | Configuración, contrato de salida y comandos |
| `moodle_tasks/cli.py` | Subcomandos `sp-sync`, `remind`, `courses` |
| `tests/fakes.py` (nuevo) | Sesión, Super Productivity y actividades falsas |

---

### Task 1: Regla de entrada

**Files:**
- Modify: `moodle_tasks/activities.py` (`is_pending`)
- Test: `tests/test_activities.py`

**Interfaces:**
- Produces: `enters_task(a: Activity, now: int) -> bool`. `is_pending` conserva su comportamiento.

- [ ] **Step 1: Rama y línea base**

```bash
cd /home/daxrpm/Desktop/Projects/moodle-tasks-scrapper && git add -A docs moodle_tasks tests && git commit -m "fix: match timeline by event id, look up one activity, open-date rule

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>" && git switch -c feat/sync-avisos && uv run pytest -q
```

Antes del commit, comprobar con `git diff --cached --stat` que no hay `.env` ni credenciales. Expected: `87 passed`.

- [ ] **Step 2: Test que falla**

Añadir a `tests/test_activities.py` (y `enters_task` al import):

```python
@pytest.mark.parametrize("over,expected", [
    ({}, True),
    ({"opens": NOW + DAY}, False),
    ({"submitted": True}, False),
    ({"submitted": None}, True),
    ({"submittable": False}, True),
    ({"deadline": NOW - 8 * DAY}, False),
    ({"deadline": None, "course_end": NOW - 1}, False),
    ({"deadline": None, "course_end": 0}, True),
])
def test_enters_task(site, over, expected):
    from dataclasses import replace
    with_assign(site)
    assert enters_task(replace(only(site), **over), NOW) is expected
```

Run: `uv run pytest tests/test_activities.py -q`
Expected: FAIL (`cannot import name 'enters_task'`).

- [ ] **Step 3: Implementar**

En `activities.py`, sustituir `is_pending` por:

```python
def _current(a: Activity, now: int) -> bool:
    """Not submitted, and recent enough or still inside its course."""
    if a.submitted is True:
        return False
    if a.deadline is None:
        return a.course_end == 0 or a.course_end > now
    return a.deadline >= now - 7 * DAY


def is_pending(a: Activity, now: int) -> bool:
    return a.submittable and _current(a, now)


def enters_task(a: Activity, now: int) -> bool:
    """Goes into the task list: open, not submitted. Work with no online
    submission goes in too, but never gets reminders."""
    return is_open(a, now) and _current(a, now)
```

- [ ] **Step 4: Verificar y commit**

Run: `uv run pytest -q`
Expected: PASS.

```bash
git add moodle_tasks tests && git commit -m "feat: define which activities enter the task list

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Estado local

**Files:**
- Create: `moodle_tasks/state.py`
- Test: `tests/test_state.py`

**Interfaces:**
- Produces:
  - `State(path)` con `locked() -> ContextManager[dict]` (candado exclusivo breve; guarda al salir sin error), `run_lock()` (candado no bloqueante; lanza `AlreadyRunning`), `snapshot() -> dict` (copia, sin escribir)
  - `MemoryState(data=None)` con la misma interfaz, sin disco
  - `StateError`, `AlreadyRunning`, `empty_state() -> dict`
  - Forma: `{"version": 1, "activities": {uid: registro}, "projects": {"<course_id>": {"id", "title"}}}`

- [ ] **Step 1: Tests que fallan**

`tests/test_state.py`:

```python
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
```

Run: `uv run pytest tests/test_state.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 2: Implementar `moodle_tasks/state.py`**

```python
"""Local state shared by the sync and the reminder jobs.

Writes are atomic and every access takes a short exclusive lock, so the two
jobs can run at the same time without losing each other's updates.
"""
from __future__ import annotations

import copy
import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class StateError(RuntimeError):
    pass


class AlreadyRunning(RuntimeError):
    pass


def empty_state() -> dict:
    return {"version": 1, "activities": {}, "projects": {}}


class State:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def _flock(self, suffix: str, blocking: bool) -> Iterator[None]:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(f"{self.path}{suffix}", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                raise AlreadyRunning("Ya hay una ejecución en curso") from None
            yield
        finally:
            os.close(fd)  # closing the descriptor releases the lock

    def _read(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return empty_state()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise StateError(f"Estado corrupto en {self.path}: {e}") from None
        if not isinstance(data, dict) or data.get("version") != 1:
            raise StateError(f"Formato de estado desconocido en {self.path}")
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    @contextmanager
    def locked(self) -> Iterator[dict]:
        """Exclusive access; changes are saved when the block ends without error."""
        with self._flock(".lock", blocking=True):
            data = self._read()
            yield data
            self._write(data)

    @contextmanager
    def run_lock(self) -> Iterator[None]:
        """Held for a whole run so two syncs never overlap."""
        with self._flock(".run", blocking=False):
            yield

    def snapshot(self) -> dict:
        with self._flock(".lock", blocking=True):
            return copy.deepcopy(self._read())


class MemoryState(State):
    """Same interface, no disk: for tests and dry runs."""

    def __init__(self, data: dict | None = None):
        self.data = data if data is not None else empty_state()

    @contextmanager
    def locked(self) -> Iterator[dict]:
        yield self.data

    @contextmanager
    def run_lock(self) -> Iterator[None]:
        yield

    def snapshot(self) -> dict:
        return copy.deepcopy(self.data)
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q`
Expected: PASS.

```bash
git add moodle_tasks tests && git commit -m "feat: add the shared local state

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Configuración de cursos

**Files:**
- Create: `moodle_tasks/courses_cfg.py`
- Test: `tests/test_courses_cfg.py`

**Interfaces:**
- Produces:
  - `CoursesConfig(folder="EPN", ignore=frozenset(), projects={}, timezone="America/Guayaquil")`
  - `load_courses(path: Path | None) -> CoursesConfig`
  - `clean_course_title(fullname: str) -> str`
  - `project_title(cfg, course_id: int, fullname: str) -> str`

- [ ] **Step 1: Tests que fallan**

`tests/test_courses_cfg.py`:

```python
import pytest

from moodle_tasks.courses_cfg import (
    CoursesConfig, clean_course_title, load_courses, project_title,
)


@pytest.mark.parametrize("raw,clean", [
    ("DATA MINING Y MACHINE LEARNING (ICCD623) GR1CC_2026-2", "Data Mining y Machine Learning"),
    ("INGENIERÍA DE SOFTWARE II (ICCD632) GR1CC_2026-2", "Ingeniería de Software II"),
    ("COMPUTACIÓN DISTRIBUIDA (ICCD654) GR2CC_2026-2", "Computación Distribuida"),
    ("TECNOLOGÍAS DE SEGURIDAD (ICCD643) GR1CC_2026-2", "Tecnologías de Seguridad"),
    ("CÁLCULO CIVIL III", "Cálculo Civil III"),
])
def test_clean_course_title(raw, clean):
    assert clean_course_title(raw) == clean


def test_defaults_when_there_is_no_file(tmp_path):
    assert load_courses(tmp_path / "missing.toml") == CoursesConfig()
    assert load_courses(None) == CoursesConfig()


def test_reads_every_field(tmp_path):
    path = tmp_path / "courses.toml"
    path.write_text('folder = "Uni"\nignore = [5, 6]\ntimezone = "UTC"\n'
                    '[projects]\n"103115" = "Compu Distribuida"\n')
    cfg = load_courses(path)
    assert (cfg.folder, cfg.ignore, cfg.timezone) == ("Uni", frozenset({5, 6}), "UTC")
    assert cfg.projects == {103115: "Compu Distribuida"}


@pytest.mark.parametrize("text", [
    'folder = ""', 'ignore = ["a"]', 'timezone = "Mars/Base"',
    '[projects]\n"x" = "T"', '[projects]\n"1" = ""', "folder = 3",
])
def test_rejects_bad_values(tmp_path, text):
    path = tmp_path / "courses.toml"
    path.write_text(text)
    with pytest.raises(ValueError):
        load_courses(path)


def test_configured_title_beats_the_course_name():
    cfg = CoursesConfig(projects={1: "Compu Distribuida"})
    assert project_title(cfg, 1, "COMPUTACIÓN DISTRIBUIDA (ICCD654) GR2CC_2026-2") == "Compu Distribuida"
    assert project_title(cfg, 2, "REDES (ICCD1) G") == "Redes"
```

Run: `uv run pytest tests/test_courses_cfg.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 2: Implementar `moodle_tasks/courses_cfg.py`**

```python
"""Per-course settings (``courses.toml``) and project naming."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_SMALL = {"y", "e", "o", "u", "de", "del", "la", "las", "el", "los", "en", "a", "al",
          "para", "con", "por"}
_ROMAN = re.compile(r"(?=[IVX])X{0,3}(IX|IV|V?I{0,3})")


@dataclass(frozen=True)
class CoursesConfig:
    folder: str = "EPN"
    ignore: frozenset[int] = frozenset()
    projects: dict[int, str] = field(default_factory=dict)
    timezone: str = "America/Guayaquil"


def load_courses(path: Path | None) -> CoursesConfig:
    if path is None or not Path(path).exists():
        return CoursesConfig()
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    folder = raw.get("folder", "EPN")
    timezone = raw.get("timezone", "America/Guayaquil")
    ignore = raw.get("ignore", [])
    projects = raw.get("projects", {})
    if not isinstance(folder, str) or not folder.strip():
        raise ValueError("folder debe ser un texto no vacío")
    if not isinstance(ignore, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in ignore):
        raise ValueError("ignore debe ser una lista de ids de curso")
    if not isinstance(projects, dict) or not all(
            k.isdigit() and isinstance(v, str) and v.strip() for k, v in projects.items()):
        raise ValueError("[projects] debe asociar un id de curso con un título")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValueError(f"Zona horaria desconocida: {timezone!r}") from None
    return CoursesConfig(folder.strip(), frozenset(ignore),
                         {int(k): v.strip() for k, v in projects.items()}, timezone)


def clean_course_title(fullname: str) -> str:
    """'DATA MINING Y ML (ICCD623) GR1CC_2026-2' -> 'Data Mining y Ml'."""
    base = re.split(r"\s*\([A-Z0-9]{4,}\)", fullname, maxsplit=1)[0].strip() or fullname.strip()
    words = []
    for i, word in enumerate(base.split()):
        if _ROMAN.fullmatch(word):
            words.append(word)
        elif i > 0 and word.lower() in _SMALL:
            words.append(word.lower())
        else:
            words.append(word.capitalize())
    return " ".join(words)


def project_title(cfg: CoursesConfig, course_id: int, fullname: str) -> str:
    return cfg.projects.get(course_id) or clean_course_title(fullname)
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q`
Expected: PASS. Si `clean_course_title` no da los resultados esperados para algún nombre, corregir la función, no el test.

```bash
git add moodle_tasks tests && git commit -m "feat: read courses.toml and name projects after courses

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Sesión MCP síncrona

**Files:**
- Create: `moodle_tasks/mcp_client.py`
- Test: `tests/test_mcp_client.py`

**Interfaces:**
- Produces:
  - `ToolFailure(tool, code, message, retryable=False)` (excepción; atributos con esos nombres)
  - `parse_result(tool, result: CallToolResult) -> Any`
  - `McpSession(opener, timeout=90.0)`: contexto con `call(tool, **arguments) -> Any`
  - `broker_session(url, bearer, timeout=90.0) -> McpSession`
  - `sp_session(dist_main, env_file, timeout=120.0, node="node") -> McpSession`

- [ ] **Step 1: Tests que fallan**

`tests/test_mcp_client.py`:

```python
import asyncio
import socket
from typing import Any

import pytest
import uvicorn
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from moodle_tasks.broker.__main__ import build_app
from moodle_tasks.broker.config import load_config
from moodle_tasks.mcp_client import McpSession, ToolFailure, broker_session, parse_result
from tests.conftest import BASE


def result(text="", error=False, structured=None):
    return CallToolResult(content=[TextContent(type="text", text=text)],
                          is_error=error, structured_content=structured)


def test_prefers_structured_content_then_json_text():
    assert parse_result("t", result("{}", structured={"a": 1})) == {"a": 1}
    assert parse_result("t", result('[{"id": "p1"}]')) == [{"id": "p1"}]


def test_json_errors_keep_their_code_and_retry_flag():
    text = '{"error": "busy", "code": "REMOTE_ACCESS_ERROR", "retryable": true}'
    with pytest.raises(ToolFailure) as info:
        parse_result("sp_x", result(text, error=True))
    assert (info.value.code, info.value.retryable, str(info.value)) == (
        "REMOTE_ACCESS_ERROR", True, "sp_x: busy")


def test_plain_text_errors_are_still_failures():
    with pytest.raises(ToolFailure) as info:
        parse_result("moodle_x", result("Error executing tool moodle_x: nope", error=True))
    assert info.value.code == "TOOL_ERROR" and not info.value.retryable


def fake_server():
    server = MCPServer("fake")

    @server.tool()
    def echo(value: int) -> dict[str, Any]:
        return {"value": value}

    @server.tool()
    def boom() -> dict[str, Any]:
        raise ToolError("no")

    return server


def test_session_calls_tools_from_plain_code():
    with McpSession(lambda: Client(fake_server())) as session:
        assert session.call("echo", value=3) == {"value": 3}
        with pytest.raises(ToolFailure):
            session.call("boom")
        assert session.call("echo", value=4) == {"value": 4}


def test_startup_errors_surface_in_the_caller():
    class Broken:
        async def __aenter__(self):
            raise ConnectionError("sin servidor")

        async def __aexit__(self, *args):
            return False

    with pytest.raises(ConnectionError):
        with McpSession(Broken):
            pass


def test_broker_session_over_http_needs_the_right_bearer(site, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    bearer = "b" * 40
    config = load_config({"MOODLE_URL": BASE, "MOODLE_TOKEN": "fake-token",
                          "BROKER_BEARER_TOKEN": bearer, "BROKER_PORT": str(port),
                          "BROKER_OUTBOX": str(tmp_path)})
    url = f"http://127.0.0.1:{port}/mcp"

    async def serve():
        server = uvicorn.Server(uvicorn.Config(
            build_app(config), host="127.0.0.1", port=port, log_level="error"))
        task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
        try:
            def use_it():
                with broker_session(url, bearer, timeout=15) as session:
                    return session.call("moodle_courses")

            def wrong_bearer():
                with broker_session(url, "x" * 40, timeout=15):
                    pass

            loop = asyncio.get_running_loop()
            assert (await loop.run_in_executor(None, use_it))["items"][0]["short"] == "CD"
            with pytest.raises(Exception):
                await loop.run_in_executor(None, wrong_bearer)
        finally:
            server.should_exit = True
            await task

    asyncio.run(serve())
```

Run: `uv run pytest tests/test_mcp_client.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 2: Implementar `moodle_tasks/mcp_client.py`**

```python
"""A synchronous face on the MCP SDK's async client.

The client stays open on a thread of its own, so plain blocking code can make
several calls over one connection (one process for stdio servers).
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import httpx2
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult

Opener = Callable[[], AbstractAsyncContextManager[Client]]


class ToolFailure(RuntimeError):
    def __init__(self, tool: str, code: str, message: str, retryable: bool = False):
        super().__init__(f"{tool}: {message}")
        self.tool, self.code, self.retryable = tool, code, retryable


def parse_result(tool: str, result: CallToolResult) -> Any:
    text = result.content[0].text if result.content and hasattr(result.content[0], "text") else ""
    if result.is_error:
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        raise ToolFailure(tool, body.get("code", "TOOL_ERROR"),
                          body.get("error", text[:300] or "error"), bool(body.get("retryable")))
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(text) if text else None


class McpSession:
    def __init__(self, opener: Opener, timeout: float = 90.0):
        self._opener = opener
        self._timeout = timeout
        self._loop = asyncio.new_event_loop()
        self._ready: Future[None] = Future()
        self._stop: asyncio.Event | None = None
        self._client: Client | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> McpSession:
        self._thread.start()
        self._ready.result(self._timeout)  # startup failures are raised here
        return self

    def __exit__(self, *exc: object) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(15)

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._main())

    async def _main(self) -> None:
        self._stop = asyncio.Event()
        try:
            async with self._opener() as client:
                self._client = client
                self._ready.set_result(None)
                await self._stop.wait()
        except BaseException as e:  # noqa: BLE001 - handed to the caller below
            if not self._ready.done():
                self._ready.set_exception(e)

    def call(self, tool: str, **arguments: Any) -> Any:
        assert self._client is not None
        future = asyncio.run_coroutine_threadsafe(
            self._client.call_tool(tool, arguments), self._loop)
        try:
            result = future.result(self._timeout)
        except TimeoutError:
            future.cancel()
            raise ToolFailure(tool, "TIMEOUT", f"sin respuesta en {self._timeout:.0f} s",
                              retryable=True) from None
        return parse_result(tool, result)


def broker_session(url: str, bearer: str, timeout: float = 90.0) -> McpSession:
    @asynccontextmanager
    async def opener():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {bearer}"},
                                      timeout=timeout) as http:
            async with Client(streamable_http_client(url, http_client=http),
                              read_timeout_seconds=timeout) as client:
                yield client

    return McpSession(opener, timeout)


def sp_session(dist_main: str, env_file: str, timeout: float = 120.0,
               node: str = "node") -> McpSession:
    params = StdioServerParameters(
        command=node, args=[dist_main],
        env={"PATH": os.environ.get("PATH", ""), "SP_ENV_FILE": env_file,
             "SP_LOG_LEVEL": "silent"})
    return McpSession(lambda: Client(params, read_timeout_seconds=timeout), timeout)
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q -W error`
Expected: PASS. Si `-W error` expone avisos de recursos sin cerrar por el hilo, cerrarlos en `__exit__` antes de seguir.

```bash
git add moodle_tasks tests && git commit -m "feat: add a synchronous MCP session

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Operaciones de Super Productivity

**Files:**
- Create: `moodle_tasks/sp.py`, `tests/fakes.py`
- Test: `tests/test_sp.py`

**Interfaces:**
- Consumes: `ToolFailure`, `Activity`.
- Produces:
  - `SpProject(id, title, folder)`, `SpUnavailable`, `TaskGone`
  - `marker(uid) -> str`, `iso(ts) -> str`, `build_notes(a: Activity, tz: ZoneInfo) -> str`
  - `SuperProductivity(session)`: `projects() -> list[SpProject]`, `create_project(title, folder) -> SpProject`, `find_task(uid) -> str | None`, `create_task(title, project_id, notes, deadline: int | None) -> str`, `set_deadline(task_id, deadline: int | None) -> None`, `set_done(task_id, done: bool) -> None`
  - `DryRunSP()`: misma interfaz; registra en `actions: list[str]` y no cambia nada
  - `tests/fakes.py`: `ScriptedSession(**respuestas)` con `.call` y `.calls`; `act(**cambios) -> dict`; `FakeSP`

- [ ] **Step 1: Falsos compartidos**

`tests/fakes.py`:

```python
"""In-memory stand-ins used by the sync and reminder tests."""
from __future__ import annotations

from typing import Any

from moodle_tasks.sp import SpProject, SpUnavailable, TaskGone
from tests.conftest import DAY, NOW


class ScriptedSession:
    def __init__(self, **responses: Any):
        self.responses = responses
        self.calls: list[tuple[str, dict]] = []

    def call(self, tool: str, **arguments: Any) -> Any:
        self.calls.append((tool, arguments))
        response = self.responses[tool]
        if isinstance(response, Exception):
            raise response
        return response(arguments) if callable(response) else response


def act(**over: Any) -> dict:
    base = dict(
        uid="assign-10", kind="assign", instance=10, cmid=100, course_id=1,
        course="DATA MINING Y MACHINE LEARNING (ICCD623) GR1CC_2026-2", course_end=0,
        title="Deber 3", description="", url="https://moodle.example.edu/mod/assign/view.php?id=100",
        opens=NOW - DAY, deadline=NOW + 2 * DAY, submittable=True, submitted=False,
        status="sin entregar")
    return {**base, **over}


class FakeSP:
    """Records every write; can be told to fail the way the real MCP does."""

    def __init__(self, projects: list[SpProject] | None = None):
        self._projects = list(projects or [])
        self.tasks: dict[str, dict] = {}
        self.writes: list[tuple] = []
        self.existing: dict[str, str] = {}  # uid -> task id found by find_task
        self.gone: set[str] = set()
        self.unavailable = False
        self._n = 0

    def _guard(self) -> None:
        if self.unavailable:
            raise SpUnavailable("Nextcloud no responde")

    def projects(self) -> list[SpProject]:
        self._guard()
        return list(self._projects)

    def create_project(self, title: str, folder: str) -> SpProject:
        self._guard()
        self._n += 1
        project = SpProject(f"p{self._n}", title, folder)
        self._projects.append(project)
        self.writes.append(("project", title, folder))
        return project

    def find_task(self, uid: str) -> str | None:
        self._guard()
        return self.existing.get(uid)

    def create_task(self, title: str, project_id: str, notes: str, deadline: int | None) -> str:
        self._guard()
        self._n += 1
        task_id = f"t{self._n}"
        self.tasks[task_id] = {"title": title, "project": project_id, "notes": notes}
        self.writes.append(("create", title, project_id, deadline))
        return task_id

    def set_deadline(self, task_id: str, deadline: int | None) -> None:
        self._guard()
        if task_id in self.gone:
            raise TaskGone(task_id)
        self.writes.append(("deadline", task_id, deadline))

    def set_done(self, task_id: str, done: bool) -> None:
        self._guard()
        if task_id in self.gone:
            raise TaskGone(task_id)
        self.writes.append(("done", task_id, done))
```

- [ ] **Step 2: Tests que fallan**

`tests/test_sp.py`:

```python
from zoneinfo import ZoneInfo

import pytest

from moodle_tasks.activities import Activity
from moodle_tasks.mcp_client import ToolFailure
from moodle_tasks.sp import (
    DryRunSP, SpProject, SpUnavailable, SuperProductivity, TaskGone, build_notes, iso, marker,
)
from tests.conftest import NOW
from tests.fakes import ScriptedSession, act

TZ = ZoneInfo("America/Guayaquil")


def test_iso_has_an_explicit_offset():
    assert iso(0) == "1970-01-01T00:00:00+00:00"


def test_notes_follow_the_spec_and_carry_the_marker():
    a = Activity(**act(description="Resolver\nlos ejercicios", opens=1_796_000_000))
    lines = build_notes(a, TZ).splitlines()
    assert lines[:3] == ["Resolver", "los ejercicios", ""]
    assert "---" in lines and f"Materia: {a.course}" in lines
    assert any(line.startswith("Abre: 2026-") for line in lines)
    assert f"Enlace: {a.url}" in lines and lines[-1] == marker("assign-10") == "ID Moodle: assign-10"


def test_notes_without_description_or_opening_date():
    lines = build_notes(Activity(**act(opens=None)), TZ).splitlines()
    assert lines[0] == "---" and not any(line.startswith("Abre") for line in lines)


def make(**responses):
    session = ScriptedSession(**responses)
    return SuperProductivity(session), session


def test_projects_and_folder_creation():
    sp, session = make(
        sp_list_projects=[{"id": "p1", "title": "Compu Distribuida", "folder": "EPN"},
                          {"id": "p2", "title": "Inbox"}],
        sp_create_project={"project": {"id": "p3", "title": "Redes", "folder": "EPN"}})
    assert sp.projects() == [SpProject("p1", "Compu Distribuida", "EPN"),
                             SpProject("p2", "Inbox", None)]
    assert sp.create_project("Redes", "EPN") == SpProject("p3", "Redes", "EPN")
    assert session.calls[-1] == ("sp_create_project", {"title": "Redes", "folder": "EPN"})


def test_find_task_matches_the_marker_line_exactly():
    tasks = [{"id": "t-prefix", "notes": "x\nID Moodle: assign-100"},
             {"id": "t-ok", "notes": "x\nID Moodle: assign-10\n"}]
    sp, session = make(sp_list_tasks={"tasks": tasks})
    assert sp.find_task("assign-10") == "t-ok"
    assert session.calls[0] == ("sp_list_tasks", {
        "search": "ID Moodle: assign-10", "status": "any", "includeSubTasks": True, "limit": 50})
    assert make(sp_list_tasks={"tasks": tasks[:1]})[0].find_task("assign-10") is None


def test_create_task_sends_the_deadline_only_when_there_is_one():
    sp, session = make(sp_create_task={"task": {"id": "t1"}})
    assert sp.create_task("Deber", "p1", "notas", NOW) == "t1"
    assert session.calls[0][1] == {"title": "Deber", "projectId": "p1", "notes": "notas",
                                   "deadlineAt": iso(NOW)}
    sp.create_task("Deber", "p1", "notas", None)
    assert "deadlineAt" not in session.calls[1][1]


def test_set_deadline_and_done():
    sp, session = make(sp_set_deadline={}, sp_complete_task={})
    sp.set_deadline("t1", NOW)
    sp.set_deadline("t1", None)
    sp.set_done("t1", True)
    assert [c for c in session.calls] == [
        ("sp_set_deadline", {"taskId": "t1", "deadlineAt": iso(NOW)}),
        ("sp_set_deadline", {"taskId": "t1", "clear": True}),
        ("sp_complete_task", {"taskId": "t1", "isDone": True}),
    ]


def test_a_missing_task_is_gone_and_a_busy_server_is_unavailable():
    sp, _ = make(sp_set_deadline=ToolFailure("sp_set_deadline", "NOT_FOUND", "x"),
                 sp_complete_task=ToolFailure("sp_complete_task", "REMOTE_ACCESS_ERROR", "x", True),
                 sp_list_projects=ToolFailure("sp_list_projects", "CONCURRENCY_ERROR", "x", True),
                 sp_create_task=ToolFailure("sp_create_task", "VALIDATION_ERROR", "x"))
    with pytest.raises(TaskGone):
        sp.set_deadline("t1", NOW)
    with pytest.raises(SpUnavailable):
        sp.set_done("t1", True)
    with pytest.raises(SpUnavailable):
        sp.projects()
    with pytest.raises(ToolFailure):  # anything else is reported, not hidden
        sp.create_task("T", "p", "n", None)


def test_dry_run_changes_nothing_and_describes_everything():
    sp = DryRunSP()
    project = sp.create_project("Redes", "EPN")
    task = sp.create_task("Deber", project.id, "n", NOW)
    sp.set_deadline(task, None)
    sp.set_done(task, True)
    assert sp.projects() == [] and sp.find_task("assign-10") is None
    assert len(sp.actions) == 4 and "Redes" in sp.actions[0] and "Deber" in sp.actions[1]
```

Run: `uv run pytest tests/test_sp.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 3: Implementar `moodle_tasks/sp.py`**

```python
"""What the sync needs from Super Productivity, over its MCP server."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .activities import Activity
from .mcp_client import ToolFailure


class SpUnavailable(RuntimeError):
    """Nextcloud unreachable or busy: stop writing and try next run."""


class TaskGone(RuntimeError):
    """The task was deleted or archived in Super Productivity."""


@dataclass(frozen=True)
class SpProject:
    id: str
    title: str
    folder: str | None


def marker(uid: str) -> str:
    return f"ID Moodle: {uid}"


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def build_notes(a: Activity, tz: ZoneInfo) -> str:
    lines: list[str] = []
    if a.description:
        lines += [a.description, ""]
    lines += ["---", f"Materia: {a.course}"]
    if a.opens:
        lines.append(f"Abre: {datetime.fromtimestamp(a.opens, tz).strftime('%Y-%m-%d %H:%M')}")
    lines += [f"Enlace: {a.url}", marker(a.uid)]
    return "\n".join(lines)


class SuperProductivity:
    def __init__(self, session: Any):
        self._session = session

    def _call(self, tool: str, **arguments: Any) -> Any:
        try:
            return self._session.call(tool, **arguments)
        except ToolFailure as e:
            if e.retryable:
                raise SpUnavailable(str(e)) from e
            raise

    def _task_call(self, tool: str, **arguments: Any) -> Any:
        try:
            return self._call(tool, **arguments)
        except ToolFailure as e:
            if e.code == "NOT_FOUND":
                raise TaskGone(arguments.get("taskId", "")) from e
            raise

    def projects(self) -> list[SpProject]:
        return [SpProject(p["id"], p["title"], p.get("folder"))
                for p in self._call("sp_list_projects")]

    def create_project(self, title: str, folder: str) -> SpProject:
        p = self._call("sp_create_project", title=title, folder=folder)["project"]
        return SpProject(p["id"], p["title"], p.get("folder"))

    def find_task(self, uid: str) -> str | None:
        found = self._call("sp_list_tasks", search=marker(uid), status="any",
                           includeSubTasks=True, limit=50)
        for task in found.get("tasks", []):
            if marker(uid) in (task.get("notes") or "").splitlines():
                return task["id"]
        return None

    def create_task(self, title: str, project_id: str, notes: str,
                    deadline: int | None) -> str:
        args: dict[str, Any] = {"title": title, "projectId": project_id, "notes": notes}
        if deadline is not None:
            args["deadlineAt"] = iso(deadline)
        return self._call("sp_create_task", **args)["task"]["id"]

    def set_deadline(self, task_id: str, deadline: int | None) -> None:
        if deadline is None:
            self._task_call("sp_set_deadline", taskId=task_id, clear=True)
        else:
            self._task_call("sp_set_deadline", taskId=task_id, deadlineAt=iso(deadline))

    def set_done(self, task_id: str, done: bool) -> None:
        self._task_call("sp_complete_task", taskId=task_id, isDone=done)


class DryRunSP:
    """Same interface; describes what would happen and touches nothing."""

    def __init__(self) -> None:
        self.actions: list[str] = []

    def projects(self) -> list[SpProject]:
        return []

    def create_project(self, title: str, folder: str) -> SpProject:
        self.actions.append(f"crear proyecto {title!r} en la carpeta {folder!r}")
        return SpProject(f"dry-p{len(self.actions)}", title, folder)

    def find_task(self, uid: str) -> str | None:
        return None

    def create_task(self, title: str, project_id: str, notes: str,
                    deadline: int | None) -> str:
        when = iso(deadline) if deadline is not None else "sin fecha límite"
        self.actions.append(f"crear tarea {title!r} ({when})")
        return f"dry-t{len(self.actions)}"

    def set_deadline(self, task_id: str, deadline: int | None) -> None:
        self.actions.append(f"fecha límite de {task_id}: {deadline}")

    def set_done(self, task_id: str, done: bool) -> None:
        self.actions.append(f"{'completar' if done else 'reabrir'} {task_id}")
```

- [ ] **Step 4: Verificar y commit**

Run: `uv run pytest -q`
Expected: PASS.

```bash
git add moodle_tasks tests && git commit -m "feat: add the Super Productivity operations

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Sincronización

**Files:**
- Create: `moodle_tasks/sync.py`
- Test: `tests/test_sync.py`

**Interfaces:**
- Consumes: `Activity`, `enters_task`, `CoursesConfig`, `project_title`, `SuperProductivity`-compatible objeto, `State`, `ToolFailure`, `build_notes`.
- Produces:
  - `Report(created, adopted, updated, completed, reopened, errors)`
  - `run_sync(*, broker, sp, state, cfg, tz, now, pause=time.sleep, log=lambda s: None) -> Report`
  - Registro en el estado por `uid`: `uid, kind, title, course_id, course, url, opens, deadline, submittable, submitted, sp_task_id, project_id, sp_deadline, completed_by_sync, gone, removed, reminders` (`reminders = {"deadline": int | None, "done": [int]}`)

- [ ] **Step 1: Tests que fallan**

`tests/test_sync.py`:

```python
from zoneinfo import ZoneInfo

from moodle_tasks.courses_cfg import CoursesConfig
from moodle_tasks.mcp_client import ToolFailure
from moodle_tasks.sp import SpProject
from moodle_tasks.state import MemoryState
from moodle_tasks.sync import run_sync
from tests.conftest import DAY, NOW
from tests.fakes import FakeSP, ScriptedSession, act

TZ = ZoneInfo("America/Guayaquil")
EPN = SpProject("p-epn", "Data Mining y Machine Learning", "EPN")


def sync(items, sp, state, *, cfg=None, now=NOW, read=(1,), errors=(), pauses=None):
    broker = ScriptedSession(moodle_activities={
        "items": items, "errors": list(errors), "courses_read": list(read)})
    return run_sync(broker=broker, sp=sp, state=state, cfg=cfg or CoursesConfig(), tz=TZ,
                    now=now, pause=(pauses if pauses is not None else []).append)


def record(state, uid="assign-10"):
    return state.snapshot()["activities"][uid]


def test_creates_the_task_with_deadline_notes_and_project():
    sp, state = FakeSP([EPN]), MemoryState()
    report = sync([act()], sp, state)
    assert (report.created, report.errors) == (1, [])
    assert sp.writes == [("create", "Deber 3", "p-epn", NOW + 2 * DAY)]
    assert "ID Moodle: assign-10" in sp.tasks["t1"]["notes"]
    assert record(state)["sp_task_id"] == "t1" and record(state)["deadline"] == NOW + 2 * DAY


def test_a_second_run_changes_nothing():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    before = list(sp.writes)
    report = sync([act()], sp, state)
    assert sp.writes == before and (report.created, report.updated, report.completed) == (0, 0, 0)


def test_creates_the_project_inside_the_folder_and_remembers_it():
    sp, state = FakeSP(), MemoryState()
    sync([act(), act(uid="assign-11", instance=11)], sp, state)
    assert sp.writes[0] == ("project", "Data Mining y Machine Learning", "EPN")
    assert [w[0] for w in sp.writes] == ["project", "create", "create"]
    assert state.snapshot()["projects"]["1"]["id"] == "p1"


def test_configured_title_reuses_an_existing_project_in_the_folder():
    sp = FakeSP([SpProject("p9", "Minería de Datos", "EPN")])
    sync([act()], sp, MemoryState(), cfg=CoursesConfig(projects={1: "minería de datos"}))
    assert sp.writes == [("create", "Deber 3", "p9", NOW + 2 * DAY)]


def test_a_project_with_the_same_name_in_another_folder_is_not_reused():
    sp = FakeSP([SpProject("p-cern", "Data Mining y Machine Learning", "CERN")])
    sync([act()], sp, MemoryState())
    assert sp.writes[0][0] == "project"


def test_waits_for_the_opening_date():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act(opens=NOW + DAY)], sp, state)
    assert sp.writes == [] and state.snapshot()["activities"] == {}
    sync([act(opens=NOW + DAY)], sp, state, now=NOW + DAY + 1)
    assert [w[0] for w in sp.writes] == ["create"]


def test_never_creates_what_is_already_submitted():
    sp = FakeSP([EPN])
    sync([act(submitted=True)], sp, MemoryState())
    assert sp.writes == []


def test_offline_work_enters_the_list():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act(submittable=False)], sp, state)
    assert record(state)["submittable"] is False and len(sp.writes) == 1


def test_deadline_changes_are_pushed_once_and_can_be_cleared():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    sync([act(deadline=NOW + 3 * DAY)], sp, state)
    sync([act(deadline=NOW + 3 * DAY)], sp, state)
    sync([act(deadline=None)], sp, state)
    assert sp.writes[1:] == [("deadline", "t1", NOW + 3 * DAY), ("deadline", "t1", None)]


def test_completes_when_moodle_says_submitted_and_reopens_if_it_undoes_it():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    report = sync([act(submitted=True)], sp, state)
    assert report.completed == 1 and sp.writes[-1] == ("done", "t1", True)
    sync([act(submitted=True)], sp, state)
    assert sp.writes.count(("done", "t1", True)) == 1
    report = sync([act(submitted=False)], sp, state)
    assert report.reopened == 1 and sp.writes[-1] == ("done", "t1", False)


def test_never_reopens_what_the_user_completed_and_ignores_unknown_state():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    sync([act(submitted=False)], sp, state)
    sync([act(submitted=None)], sp, state)
    assert [w[0] for w in sp.writes] == ["create"]


def test_adopts_a_task_that_already_has_the_marker():
    sp, state = FakeSP([EPN]), MemoryState()
    sp.existing["assign-10"] = "t-old"
    report = sync([act()], sp, state)
    assert (report.adopted, report.created) == (1, 0)
    assert sp.writes == [("deadline", "t-old", NOW + 2 * DAY)]
    assert record(state)["sp_task_id"] == "t-old"


def test_a_deleted_task_is_never_recreated():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    sp.gone.add("t1")
    report = sync([act(deadline=NOW + 3 * DAY)], sp, state)
    assert report.errors == [] and record(state)["gone"] is True
    sync([act(deadline=NOW + 4 * DAY)], sp, state)
    assert [w[0] for w in sp.writes] == ["create"]


def test_an_unavailable_server_stops_the_writes_but_keeps_what_reminders_need():
    sp, state = FakeSP([EPN]), MemoryState()
    sp.unavailable = True
    report = sync([act(), act(uid="assign-11", instance=11)], sp, state)
    assert sp.writes == [] and len(report.errors) == 1
    assert record(state)["sp_task_id"] is None and record(state)["deadline"] == NOW + 2 * DAY
    sp.unavailable = False
    assert sync([act(), act(uid="assign-11", instance=11)], sp, state).created == 2


def test_removed_is_only_decided_for_courses_that_were_read():
    sp, state = FakeSP([EPN]), MemoryState()
    sync([act()], sp, state)
    sync([], sp, state, read=())
    assert record(state)["removed"] is False
    sync([], sp, state, read=(1,))
    assert record(state)["removed"] is True
    sync([act()], sp, state)
    assert record(state)["removed"] is False


def test_ignored_courses_are_left_alone():
    sp = FakeSP([EPN])
    sync([act()], sp, MemoryState(), cfg=CoursesConfig(ignore=frozenset({1})))
    assert sp.writes == []


def test_one_second_between_writes_but_not_before_the_first():
    pauses: list[float] = []
    sync([act(), act(uid="assign-11", instance=11)], FakeSP(), MemoryState(), pauses=pauses)
    assert pauses == [1.0, 1.0]  # project, task, task


def test_moodle_errors_fail_the_run_without_stopping_it():
    sp = FakeSP([EPN])
    report = sync([act()], sp, MemoryState(), errors=["CD: fallo"])
    assert report.errors == ["CD: fallo"] and report.created == 1


def test_a_tool_failure_on_one_task_does_not_block_the_rest():
    class Picky(FakeSP):
        def create_task(self, title, *args):
            if title == "Malo":
                raise ToolFailure("sp_create_task", "VALIDATION_ERROR", "no")
            return super().create_task(title, *args)

    sp = Picky([EPN])
    report = sync([act(title="Malo"), act(uid="assign-11", instance=11)], sp, MemoryState())
    assert report.created == 1 and len(report.errors) == 1 and "assign-10" in report.errors[0]
```

Run: `uv run pytest tests/test_sync.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 2: Implementar `moodle_tasks/sync.py`**

```python
"""Moodle activities -> Super Productivity tasks.

Idempotent and conservative: it only creates a task, moves its deadline and
ticks or unticks the box it ticked itself. Titles and notes are written once.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

from .activities import Activity, enters_task
from .courses_cfg import CoursesConfig, project_title
from .mcp_client import ToolFailure
from .sp import SpProject, SpUnavailable, TaskGone, build_notes
from .state import State


@dataclass
class Report:
    created: int = 0
    adopted: int = 0
    updated: int = 0
    completed: int = 0
    reopened: int = 0
    errors: list[str] = field(default_factory=list)


def _new_record(a: Activity) -> dict:
    return {"uid": a.uid, "kind": a.kind, "course_id": a.course_id, "sp_task_id": None,
            "project_id": None, "sp_deadline": None, "completed_by_sync": False,
            "gone": False, "removed": False, "reminders": {"deadline": None, "done": []}}


def _refresh(rec: dict, a: Activity) -> None:
    rec.update(title=a.title, course=a.course, url=a.url, opens=a.opens, deadline=a.deadline,
               submittable=a.submittable, submitted=a.submitted, removed=False)


class Syncer:
    def __init__(self, sp: Any, state: State, cfg: CoursesConfig, tz: ZoneInfo, now: int,
                 pause: Callable[[float], None]):
        self.sp, self.state, self.cfg, self.tz, self.now, self._pause = sp, state, cfg, tz, now, pause
        self.report = Report()
        self._projects: list[SpProject] | None = None
        self._wrote = False

    def _gap(self) -> None:
        """One second between writes: Nextcloud has answered HTTP 429 before."""
        if self._wrote:
            self._pause(1.0)
        self._wrote = True

    def _patch(self, uid: str, **fields: Any) -> None:
        with self.state.locked() as st:
            st["activities"][uid].update(fields)

    def _remember(self, course_id: int, project: SpProject) -> str:
        with self.state.locked() as st:
            st["projects"][str(course_id)] = {"id": project.id, "title": project.title}
        return project.id

    def project_for(self, a: Activity) -> str:
        if self._projects is None:
            self._projects = self.sp.projects()
        saved = self.state.snapshot()["projects"].get(str(a.course_id))
        if saved and any(p.id == saved["id"] for p in self._projects):
            return saved["id"]
        title = project_title(self.cfg, a.course_id, a.course)
        for p in self._projects:
            if p.title.casefold() == title.casefold() and \
                    (p.folder or "").casefold() == self.cfg.folder.casefold():
                return self._remember(a.course_id, p)
        self._gap()
        created = self.sp.create_project(title, self.cfg.folder)
        self._projects.append(created)
        return self._remember(a.course_id, created)

    def create_or_adopt(self, a: Activity, rec: dict) -> None:
        project_id = self.project_for(a)
        existing = self.sp.find_task(a.uid)
        if existing:
            self._patch(a.uid, sp_task_id=existing, project_id=project_id,
                        sp_deadline=None, completed_by_sync=False)
            self.report.adopted += 1
            self.update(a, {**rec, "sp_task_id": existing, "sp_deadline": None,
                            "completed_by_sync": False})
            return
        self._gap()
        task_id = self.sp.create_task(a.title or a.uid, project_id,
                                      build_notes(a, self.tz), a.deadline)
        self._patch(a.uid, sp_task_id=task_id, project_id=project_id, sp_deadline=a.deadline)
        self.report.created += 1

    def update(self, a: Activity, rec: dict) -> None:
        task_id = rec["sp_task_id"]
        if rec["sp_deadline"] != a.deadline:
            self._gap()
            self.sp.set_deadline(task_id, a.deadline)
            self._patch(a.uid, sp_deadline=a.deadline)
            self.report.updated += 1
        if a.submitted is True and not rec["completed_by_sync"]:
            self._gap()
            self.sp.set_done(task_id, True)
            self._patch(a.uid, completed_by_sync=True)
            self.report.completed += 1
        elif (a.submitted is False and rec["completed_by_sync"]
              and (a.deadline is None or a.deadline > self.now)):
            self._gap()
            self.sp.set_done(task_id, False)
            self._patch(a.uid, completed_by_sync=False)
            self.report.reopened += 1

    def apply(self, a: Activity, rec: dict) -> bool:
        """Returns False when Super Productivity is unavailable: stop writing."""
        try:
            if rec["sp_task_id"] is None:
                self.create_or_adopt(a, rec)
            else:
                self.update(a, rec)
        except SpUnavailable as e:
            self.report.errors.append(f"Super Productivity no disponible: {e}")
            return False
        except TaskGone:
            self._patch(a.uid, gone=True)
        except ToolFailure as e:
            self.report.errors.append(f"{a.uid}: {e}")
        return True


def run_sync(*, broker: Any, sp: Any, state: State, cfg: CoursesConfig, tz: ZoneInfo,
             now: int, pause: Callable[[float], None] = time.sleep,
             log: Callable[[str], None] = lambda s: None) -> Report:
    data = broker.call("moodle_activities")
    acts = {a["uid"]: Activity(**a) for a in data["items"] if a["course_id"] not in cfg.ignore}
    read = set(data.get("courses_read", []))
    syncer = Syncer(sp, state, cfg, tz, now, pause)
    syncer.report.errors += list(data.get("errors", []))

    with state.locked() as st:  # local bookkeeping first: reminders depend on it
        records = st["activities"]
        for uid, a in acts.items():
            if uid in records:
                _refresh(records[uid], a)
            elif enters_task(a, now):
                records[uid] = _new_record(a)
                _refresh(records[uid], a)
        for uid, rec in records.items():
            if uid not in acts and rec["course_id"] in read:
                rec["removed"] = True
        work = {uid: dict(rec) for uid, rec in records.items()
                if not rec["removed"] and not rec["gone"] and uid in acts}

    for uid, rec in work.items():
        log(f"{uid}: {acts[uid].title}")
        if not syncer.apply(acts[uid], rec):
            break
    return syncer.report
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q`
Expected: PASS.

```bash
git add moodle_tasks tests && git commit -m "feat: sync Moodle activities into Super Productivity

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Avisos

**Files:**
- Create: `moodle_tasks/remind.py`
- Test: `tests/test_remind.py`

**Interfaces:**
- Consumes: `State`, `clean_course_title`.
- Produces:
  - `run_reminders(*, broker, state, now, tz, host) -> str | None`
  - `sample_message(now, tz) -> str`
  - `clean_line(text, limit=120) -> str`, `when(deadline, now, tz) -> str`, `safe_url(url, host) -> str | None`

- [ ] **Step 1: Tests que fallan**

`tests/test_remind.py`:

```python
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
```

Run: `uv run pytest tests/test_remind.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 2: Implementar `moodle_tasks/remind.py`**

```python
"""Deadline reminders at 60 and 10 minutes, only for work still not submitted.

Everything Moodle writes (titles, course names, links) is untrusted: the message
ends up in the conversation of an agent, so it is flattened to plain lines.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .courses_cfg import clean_course_title
from .state import State


@dataclass(frozen=True)
class Due:
    uid: str
    title: str
    course: str
    url: str | None
    deadline: int
    threshold: int
    verified: bool = True


def _threshold(remaining: int) -> int | None:
    if remaining <= 0:
        return None
    if remaining <= 600:
        return 10
    if remaining <= 3600:
        return 60
    return None


def clean_line(text: str, limit: int = 120) -> str:
    one = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def safe_url(url: str | None, host: str | None) -> str | None:
    if not url or any(ch.isspace() for ch in url):
        return None
    parts = urlsplit(url)
    return url if parts.scheme == "https" and parts.hostname == host else None


def when(deadline: int, now: int, tz: ZoneInfo) -> str:
    end, today = datetime.fromtimestamp(deadline, tz), datetime.fromtimestamp(now, tz)
    if end.date() == today.date():
        return f"Cierra {end:%H:%M}"
    return f"Cierra {end:%d/%m %H:%M}"


def render(d: Due, now: int, tz: ZoneInfo, host: str | None) -> str:
    lines = [f"⏰ Faltan {d.threshold} min — sin entregar",
             f"{clean_line(clean_course_title(d.course), 60)}: {clean_line(d.title)}",
             when(d.deadline, now, tz)]
    if not d.verified:
        lines.append("(no pude verificar la entrega)")
    if (link := safe_url(d.url, host)) is not None:
        lines.append(link)
    return "\n".join(lines)


def _submitted(broker: Any, uid: str) -> bool | None:
    # Any failure means "could not verify": it is reported in the message, not hidden.
    try:
        return broker.call("moodle_activity_status", uid=uid)["submitted"]
    except Exception:  # noqa: BLE001
        return None


def run_reminders(*, broker: Any, state: State, now: int, tz: ZoneInfo,
                  host: str | None) -> str | None:
    candidates: list[Due] = []
    with state.locked() as st:
        for rec in st["activities"].values():
            deadline = rec.get("deadline")
            if rec.get("removed") or not rec.get("submittable") or deadline is None:
                continue
            threshold = _threshold(deadline - now)
            if threshold is None:
                continue
            done = rec.get("reminders", {})
            if done.get("deadline") == deadline and threshold in done.get("done", []):
                continue
            candidates.append(Due(rec["uid"], rec.get("title", ""), rec.get("course", ""),
                                  rec.get("url"), deadline, threshold))

    to_send: list[Due] = []
    for due in candidates:  # network outside the lock
        submitted = _submitted(broker, due.uid)
        if submitted is not True:
            to_send.append(Due(**{**due.__dict__, "verified": submitted is False}))

    with state.locked() as st:
        for due in candidates:
            rec = st["activities"].get(due.uid)
            if rec is None or rec.get("deadline") != due.deadline:
                continue  # the sync moved it meanwhile; evaluate again next minute
            reminders = rec.get("reminders") or {}
            done = set(reminders.get("done", [])) if reminders.get("deadline") == due.deadline else set()
            done |= {due.threshold} | ({60} if due.threshold == 10 else set())
            rec["reminders"] = {"deadline": due.deadline, "done": sorted(done)}

    if not to_send:
        return None
    return "\n\n".join(render(d, now, tz, host) for d in to_send)


def sample_message(now: int, tz: ZoneInfo) -> str:
    sample = Due("assign-0", "Deber de ejemplo", "EJEMPLO (ICCD000) GR1CC_2026-2",
                 None, now + 3600, 60)
    return render(sample, now, tz, None)
```

- [ ] **Step 3: Verificar y commit**

Run: `uv run pytest -q`
Expected: PASS.

```bash
git add moodle_tasks tests && git commit -m "feat: add the deadline reminders

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Comandos, contrato de salida y validación real

**Files:**
- Create: `moodle_tasks/jobs.py`
- Modify: `moodle_tasks/cli.py`, `.env.example`, `README.md`
- Test: `tests/test_jobs.py`

**Interfaces:**
- Consumes: todo lo anterior.
- Produces:
  - `JobConfig(broker_url, bearer, state_path, courses_path, sp_dist, sp_env_file, moodle_host)`, `load_job_config(env) -> JobConfig`
  - `JobResult(message: str | None = None, errors: list[str] = [])`
  - `emit(result, secrets, out, err) -> int`
  - `sp_sync_job(cfg, now, dry_run=False, log=...) -> JobResult`, `remind_job(cfg, now, test=False) -> JobResult`, `courses_job(cfg) -> JobResult`
  - `run_cli(cmd, args, env) -> int`
  - `moodle-tasks sp-sync [--dry-run] [--verbose]`, `moodle-tasks remind [--test] [--verbose]`, `moodle-tasks courses`

- [ ] **Step 1: Tests que fallan**

`tests/test_jobs.py`:

```python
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
    assert cfg.broker_url == "http://127.0.0.1:8765/mcp" and BEARER not in repr(cfg)
    assert cfg.moodle_host == "aulasvirtuales.epn.edu.ec"
    for change in ({"BROKER_BEARER_TOKEN": "corto"}, {"BROKER_URL": "http://10.0.0.5:8765/mcp"},
                   {"BROKER_URL": "https://127.0.0.1:8765/mcp"}):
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
```

Run: `uv run pytest tests/test_jobs.py -q`
Expected: FAIL (módulo inexistente).

- [ ] **Step 2: Implementar `moodle_tasks/jobs.py`**

```python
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
from .remind import run_reminders, sample_message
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
    url = (env.get("BROKER_URL") or "http://127.0.0.1:8765/mcp").strip()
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
    with broker_session(cfg.broker_url, cfg.bearer, timeout=15) as broker:
        message = run_reminders(broker=broker, state=State(cfg.state_path), now=now, tz=tz,
                                host=cfg.moodle_host)
    return JobResult(message)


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
        result = JobResult(errors=[f"Error inesperado ({type(e).__name__}): {e}"])
    return emit(result, [s for s in secrets if s], sys.stdout, sys.stderr)
```

- [ ] **Step 3: Cablear en `cli.py`**

En `moodle_tasks/cli.py`, tras el parser de `sync` (antes de `argv = list(...)`):

```python
    p = sub.add_parser("sp-sync", help="lleva las actividades de Moodle a Super Productivity")
    p.add_argument("--dry-run", action="store_true", help="muestra qué haría, sin escribir")
    p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("remind", help="avisos 60 y 10 minutos antes del cierre")
    p.add_argument("--test", action="store_true", help="imprime un mensaje de ejemplo")
    p.add_argument("--verbose", action="store_true")
    sub.add_parser("courses", help="lista id y nombre de tus cursos (para courses.toml)")
```

Sustituir la línea `if not any(a in ("token", "sync", "-h", "--help") for a in argv):` por:

```python
    if not any(a in ("token", "sync", "sp-sync", "remind", "courses", "-h", "--help")
               for a in argv):
```

Justo después de `cmd = args.cmd`:

```python
    if cmd in ("sp-sync", "remind", "courses"):
        from .jobs import run_cli
        sys.exit(run_cli(cmd, args, os.environ))
```

Añadir a `.env.example`:

```ini

# Jobs de OpenClaw (sp-sync, remind)
BROKER_URL=http://127.0.0.1:8765/mcp
SP_MCP_DIST=
SP_ENV_FILE=
# STATE_PATH=~/.local/state/moodle-tasks/state.json
# COURSES_TOML=~/.config/moodle-tasks/courses.toml
```

Añadir a `README.md`, antes de `## Tests`:

````markdown
## Sincronización con Super Productivity

```bash
uv run moodle-tasks courses            # ids para courses.toml
uv run moodle-tasks sp-sync --dry-run  # qué haría, sin escribir
uv run moodle-tasks sp-sync            # crea/actualiza tareas en EPN/<materia>
uv run moodle-tasks remind --test      # mensaje de ejemplo
```

Una actividad entra cuando abre. `courses.toml`:

```toml
folder = "EPN"
timezone = "America/Guayaquil"
ignore = []                      # ids de cursos que no se sincronizan
[projects]
"103115" = "Compu Distribuida"   # id del curso = proyecto existente
```

Salida para OpenClaw: sin novedades `NO_REPLY`; con avisos, solo el mensaje; si falla, una línea en stderr y código 1.
````

- [ ] **Step 4: Verificar y commit**

```bash
uv run pytest -q -W error && uv build && uv run moodle-tasks --help | grep -E "sp-sync|remind|courses"
git add moodle_tasks tests README.md .env.example && git commit -m "feat: add the sp-sync, remind and courses commands

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

Expected: tests en verde y los tres subcomandos en la ayuda.

- [ ] **Step 5: Validación con la cuenta real (necesita a Dax)**

Con el `.env` de Dax (sin leerlo) y el broker de la fase 2:

1. Arrancar el broker en segundo plano: `uv run --env-file .env moodle-broker` (puerto 8765).
2. `STATE_PATH=$(mktemp -d)/state.json uv run --env-file .env moodle-tasks courses` → lista los 5 cursos.
3. Lo mismo con `sp-sync --dry-run` → debe proponer crear el proyecto `Ingeniería de Software II` en `EPN` y la tarea `Prueba 1`, y nada más (las otras 7 aún no abren).
4. `remind` con un estado vacío → stdout `NO_REPLY`, stderr vacío, código 0; `remind --test` → mensaje de ejemplo.
5. Con `SP_MCP_DIST` apuntando al `dist/main.js` local y `SP_ENV_FILE` vacío de credenciales válidas, `sp-sync` debe terminar con una sola línea en stderr, sin traceback ni secretos y código 1: comprueba el camino stdio y el contrato de error sin escribir en Super Productivity.
6. Anotar en el spec, sección 12, lo comprobado. **No** ejecutar `sp-sync` real contra el Nextcloud de Dax: eso es de la fase 5, con la carpeta de pruebas.
7. Parar el broker y borrar el estado temporal.

Sin credenciales, reportar este paso como **no ejecutado**.

- [ ] **Step 6: Revisión**

Ejecutar `differential-review` y `/code-review` sobre `git diff feat/broker-lectura...feat/sync-avisos`, resolver lo confirmado y escribir `docs/superpowers/reviews/2026-12-01-fase-3-review.md`. Fusión, push y despliegue esperan la orden de Dax.

---

## Autorrevisión contra el spec

| Sección | Cobertura |
|---|---|
| 3.1 Qué entra | Task 1 (`enters_task`), Task 6 (`ignore`, registros y `removed`) |
| 3.4 Proyecto por materia | Task 3 y `Syncer.project_for` (Task 6) |
| 3.5 Contenido y actualizaciones | Task 5 (`build_notes`), Task 6 (`update`) |
| 3.6 Sin duplicados | Task 2 (estado), Task 6 (marcador, `gone`, pausa de 1 s) |
| 4 Avisos | Task 7 |
| 5 Contrato con OpenClaw | Task 8 (`emit`, `AlreadyRunning`) |
| 8 Errores y seguridad | Tasks 6 y 8 (errores por actividad, texto no confiable aplanado, Bearer solo local) |
| 9 Aceptación 1 y 5 | Task 8, Step 5 |

Decisiones tomadas aquí y no explícitas en el spec: las actividades sin entrega en línea entran en la lista pero no tienen avisos; el estado de la fase 3 no guarda el título ni las notas de Super Productivity, solo lo que hace falta para actualizar la fecha y la casilla.
