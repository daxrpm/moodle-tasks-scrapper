from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from .client import Moodle, MoodleError
from .collect import collect
from .ics import to_ics


def load_dotenv(path: str = ".env") -> None:
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name) or default


def get_client(args) -> Moodle:
    url = args.url or env("MOODLE_URL", "https://aulasvirtuales.epn.edu.ec")
    token = env("MOODLE_TOKEN")
    if not token:
        user, pwd = env("MOODLE_USERNAME"), env("MOODLE_PASSWORD")
        if not (user and pwd):
            sys.exit("Falta MOODLE_TOKEN o MOODLE_USERNAME + MOODLE_PASSWORD (ver .env.example)")
        token = Moodle.get_token(url, user, pwd)
    return Moodle(url, token)


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    ap = argparse.ArgumentParser(prog="moodle-tasks",
                                 description="Extrae tareas/eventos de Moodle a ICS, JSON o CalDAV")
    ap.add_argument("--url", help="URL de Moodle (o MOODLE_URL)")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("token", help="obtiene y muestra el token del servicio móvil")

    s = sub.add_parser("sync", help="descarga tareas y las exporta")
    s.add_argument("--ics", default="moodle.ics", help="archivo ICS de salida ('' para omitir)")
    s.add_argument("--json", default="moodle.json", help="archivo JSON de salida ('' para omitir)")
    s.add_argument("--mode", choices=["todo", "event", "both"], default="todo",
                   help="VTODO (apps de tareas), VEVENT (calendarios) o ambos")
    s.add_argument("--days-back", type=int, default=30)
    s.add_argument("--days-ahead", type=int, default=180)
    s.add_argument("--pending-only", action="store_true", help="omite las ya entregadas/completadas")
    s.add_argument("--no-submissions", action="store_true",
                   help="no consulta el estado de entrega de cada tarea (más rápido)")
    s.add_argument("--caldav", action="store_true",
                   help="sube a CalDAV (CALDAV_URL, CALDAV_USERNAME, CALDAV_PASSWORD)")

    p = sub.add_parser("sp-sync", help="lleva las actividades de Moodle a Super Productivity")
    p.add_argument("--dry-run", action="store_true", help="muestra qué haría, sin escribir")
    p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("remind", help="avisos 60 y 10 minutos antes del cierre")
    p.add_argument("--test", action="store_true", help="imprime un mensaje de ejemplo")
    p.add_argument("--verbose", action="store_true")
    sub.add_parser("courses", help="lista id y nombre de tus cursos (para courses.toml)")

    argv = list(sys.argv[1:] if argv is None else argv)
    if not any(a in ("token", "sync", "sp-sync", "remind", "courses", "-h", "--help")
               for a in argv):
        argv.append("sync")
    args = ap.parse_args(argv)
    cmd = args.cmd
    if cmd in ("sp-sync", "remind", "courses"):
        from .jobs import run_cli
        sys.exit(run_cli(cmd, args, os.environ))

    try:
        if cmd == "token":
            print(get_client(args).token)
            return
        m = get_client(args)
        tasks = collect(m, args.days_back, args.days_ahead, not args.no_submissions,
                        log=lambda s: print(s, file=sys.stderr))
    except MoodleError as e:
        sys.exit(f"Error de Moodle: {e}")

    if args.pending_only:
        tasks = [t for t in tasks if not t.completed]

    for t in tasks:
        mark = {True: "✔", False: "☐", None: "·"}[t.completed]
        due = datetime.fromtimestamp(t.due).strftime("%Y-%m-%d %H:%M")
        print(f"{mark} {due}  [{t.course_short}] {t.title}  ({t.kind}{', ' + t.status if t.status else ''})")

    if args.ics:
        Path(args.ics).write_text(to_ics(tasks, args.mode), encoding="utf-8")
        print(f"ICS -> {args.ics}", file=sys.stderr)
    if args.json:
        Path(args.json).write_text(json.dumps([t.to_dict() for t in tasks], ensure_ascii=False,
                                              indent=2), encoding="utf-8")
        print(f"JSON -> {args.json}", file=sys.stderr)
    if args.caldav:
        from .caldav import CalDAV
        url, u, p = env("CALDAV_URL"), env("CALDAV_USERNAME"), env("CALDAV_PASSWORD")
        if not (url and u and p):
            sys.exit("Faltan CALDAV_URL / CALDAV_USERNAME / CALDAV_PASSWORD")
        kind = "VEVENT" if args.mode == "event" else "VTODO"
        CalDAV(url, u, p).push(tasks, kind, log=lambda s: print(s, file=sys.stderr))
