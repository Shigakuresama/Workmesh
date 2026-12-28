"""Command-line control plane. Run inside the intended Git checkout."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing

from . import __version__
from .git import GitError, Repo
from .origins import CHANNELS
from .privacy import encode
from .report import text_analysis, text_coordination, text_status
from .service import discuss, feedback, import_pulls, publish, question, report
from .state import CLIENTS, FINAL, KINDS, STATUSES, Store, actor_id


def parser():
    p = argparse.ArgumentParser(
        prog="workmesh", description="Coordina las sesiones locales de este proyecto."
    )
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--json", action="store_true", help="Salida JSON para herramientas")
    p.add_argument("--actor", help="Identificador que recibió esta sesión en el hook")
    p.add_argument("--session", help="Nombre local estable para una terminal sin hooks")
    p.add_argument("--client", choices=CLIENTS)
    commands = p.add_subparsers(dest="action")
    status = commands.add_parser("status", help="Ver actividad, archivos, avisos y orden orientativo")
    status.add_argument(
        "--topic",
        help="Buscar una frase no sensible en la documentación y priorizar decisiones relacionadas",
    )
    status.add_argument(
        "--peer-branch",
        action="append",
        help="Priorizar una rama informada por otro equipo usando referencias locales",
    )
    status.add_argument("--deep", action="store_true", help="Incluir consumidores indirectos")
    status.add_argument("--branches", type=int, default=4, choices=range(21), metavar="0..20")
    status.add_argument("--quick", action="store_true", help="Omitir la búsqueda en ramas sin sesión")
    for name in ("plan", "update"):
        cmd = commands.add_parser(
            name, help="Registrar una tarea" if name == "plan" else "Actualizar la tarea"
        )
        cmd.add_argument("title" if name == "plan" else "--title")
        cmd.add_argument("paths", nargs="*", help="Rutas relativas a la raíz del proyecto")
        cmd.add_argument("--status", choices=STATUSES, default="active" if name == "plan" else None)
        cmd.add_argument("--pr", type=int)
        cmd.add_argument("--alias", help="Apodo opcional para esta sesión")
        cmd.add_argument("--expected", type=int, help="Rechazar si cambió la revisión")
        cmd.add_argument("--replace", action="store_true", help="Comenzar otro plan en la misma sesión")
        for k in KINDS:
            cmd.add_argument("--" + k, action="append", metavar="KEY=VALUE")
        cmd.add_argument("--source", default="", help="Archivo de referencia para las declaraciones")
        cmd.add_argument("--needs", action="append", metavar="ID")
        cmd.add_argument("--avoids", action="append", metavar="PACKAGE")
    cmd = commands.add_parser("finish", help="Cerrar la tarea y liberar las intenciones")
    cmd.add_argument("--status", choices=FINAL, default="done")
    cmd = commands.add_parser("discuss", help="Coordinar una duda concreta sobre un solapamiento actual")
    cmd.add_argument("case", help="Identificador del aviso en status")
    response = cmd.add_mutually_exclusive_group()
    response.add_argument("--answer", help="Resumen breve de la respuesta explícita del usuario")
    response.add_argument("--concern", help="Indicar una contradicción con una respuesta compartida")
    response.add_argument(
        "--reopen",
        action="store_true",
        help="Replantear una pregunta cuya respuesta se ha quedado desactualizada",
    )

    def attribution(command):
        command.add_argument(
            "--channel", choices=(*CHANNELS, "unknown"), help="Canal de entrada de este mensaje"
        )
        command.add_argument("--speaker", help="Nombre indicado expresamente para este mensaje")

    attribution(cmd)
    cmd = commands.add_parser("send", help="Enviar un mensaje al buzón local de otra sesión")
    cmd.add_argument("to")
    cmd.add_argument("message")
    attribution(cmd)
    commands.add_parser(
        "origins", help="Canales observados en las ocho últimas intervenciones de esta sesión"
    )
    cmd = commands.add_parser("devices", help="Ver o nombrar los aparatos emparejados con T3")
    choice = cmd.add_mutually_exclusive_group()
    choice.add_argument("--name", nargs=2, metavar=("ID", "NOMBRE"), help="Poner nombre a un aparato")
    choice.add_argument("--forget", metavar="ID", help="Quitar el nombre de un aparato")
    commands.add_parser("inbox", help="Consultar mensajes sin marcarlos como leídos")
    commands.add_parser("ack", help="Confirmar la lectura").add_argument("message_id")
    commands.add_parser("index", help="Preparar o reanudar el análisis local y mostrar la cobertura")
    cmd = commands.add_parser("impact", help="Recomendar pruebas proporcionales")
    cmd.add_argument("paths", nargs="*")
    cmd.add_argument("--deep", action="store_true", help="Ampliar el análisis de consumidores y pruebas")
    cmd = commands.add_parser("inspect", help="Buscar usos y tareas antes de retirar código")
    cmd.add_argument("path")
    cmd.add_argument("--symbol")
    cmd.add_argument("--deep", action="store_true", help="Ampliar el análisis de referencias")
    relay = commands.add_parser(
        "relay", help="Contrastar una regla entre dos clones sin sincronizar los registros"
    )
    options = relay.add_subparsers(dest="operation", required=True)
    offer = options.add_parser("offer", help="Crear una referencia breve sin el valor")
    offer.add_argument("path", help="Documento de Git relativo al proyecto")
    offer.add_argument("key")
    offer.add_argument("--ttl", type=int, default=3600, help="Vigencia en segundos, hasta un día")
    check = options.add_parser(
        "check", help="Verificar una referencia JSON recibida por entrada estándar"
    )
    check.add_argument("--peer-branch", help="Rama o copia local del remoto ya disponible")
    commands.add_parser("prs", help="Importar una captura de PR en JSON por la entrada estándar")
    commands.add_parser("config", help="Leer configuración local o actualizarla con JSON por stdin")
    commands.add_parser("doctor", help="Comprobar estado local y configuración")
    cmd = commands.add_parser("verify", help="Ejecutar una prueba local explícita tras --")
    cmd.add_argument("--tag", required=True)
    cmd.add_argument(
        "--share", action="store_true", help="Solo para pruebas opcionales y autocontenidas"
    )
    cmd.add_argument("--context", default="")
    cmd.add_argument("command", nargs=argparse.REMAINDER)
    commands.add_parser("mcp", help="Iniciar el servidor local por entrada y salida estándar")
    return p


def identity(args):
    if args.session or args.actor:
        return args.client or "cli", args.session
    found = []
    for name, key in (
        ("codex", "CODEX_THREAD_ID"),
        ("claude", "CLAUDE_CODE_SESSION_ID"),
        ("antigravity", "ANTIGRAVITY_CONVERSATION_ID"),
    ):
        if os.environ.get(key) and (not args.client or name == args.client):
            found.append((name, os.environ[key]))
    if len(found) == 1:
        return found[0]
    if found and args.action in {
        "plan",
        "update",
        "finish",
        "discuss",
        "origins",
        "inbox",
        "send",
        "ack",
        "verify",
    }:
        raise ValueError("Multiple clients detected. Select --actor, --client or --session.")
    return args.client or "cli", "pid-" + str(os.getppid())


def key_values(pairs):
    result = {}
    for item in pairs or []:
        name, sep, value = item.partition("=")
        if not sep or not value or not name:
            raise ValueError("Use KEY=VALUE")
        result[name] = value
    return result


def read_json():
    text = sys.stdin.buffer.read((1 << 20) + 1)
    if len(text) > 1 << 20:
        raise ValueError("Input is too large")
    return json.loads(text) if text.strip() else None


def run_command(db, args):
    client, session = identity(args)
    who = args.actor or actor_id(db.repo, client, session)
    action = args.action or "status"
    if args.actor and not db.own(who) and args.action != "discuss":
        raise ValueError("Unknown actor on this branch. Refresh the status.")
    if action == "status":
        return report(
            db,
            args.actor or (who if db.own(who) and args.session else None),
            topic=getattr(args, "topic", None),
            peer_branches=getattr(args, "peer_branch", None) or [],
            quick=getattr(args, "quick", False),
            branches=getattr(args, "branches", 4),
            deep=getattr(args, "deep", False),
        )
    if action in ("plan", "update", "finish"):
        kw = {}
        if action != "finish":
            kw = {
                k: getattr(args, k)
                for k in (
                    "title",
                    "alias",
                    "paths",
                    "pr",
                    "expected",
                    "replace",
                    "source",
                    "needs",
                    "avoids",
                )
            }
            kw.update({k: key_values(getattr(args, k)) for k in KINDS})
        if action != "plan" and not db.own(who):
            raise ValueError("Start your session with plan or use --actor")
        row = publish(db, client, session, actor=args.actor, status=args.status, **kw)
        return {
            **(question(db, row["id"]) if action != "finish" else {}),
            **{k: row[k] for k in ("id", "revision", "title", "status", "branch")},
            "related": feedback(db, row["id"]) if action != "finish" else [],
        }
    if action == "discuss":
        return discuss(
            db, who, args.case, args.answer, args.concern, args.channel, args.speaker, reopen=args.reopen
        )
    if action == "devices":
        from . import devices

        if args.name:
            devices.rename(*args.name)
        elif args.forget:
            devices.rename(args.forget, None)
        return {"devices": devices.known()}
    if action == "origins":
        current = db.own(who)
        if not current:
            raise ValueError("Select your own current session with --actor")
        return {"actor": who, "inputs": json.loads(current["details"]).get("inputs", [])}
    if action == "inbox":
        return {"actor": who, "messages": db.inbox(who)}
    if action == "send":
        return {"id": db.send(who, args.to, args.message, args.channel, args.speaker)}
    if action == "ack":
        return {"acknowledged": db.ack(who, args.message_id)}
    if action == "index":
        from .catalog import index_project

        view = index_project(db, [], deep=True)
        return {"coverage": view["coverage"], "partial": view["partial"]}
    if action in ("impact", "inspect"):
        from .impact import impact, inspect_removal

        if action == "inspect":
            return inspect_removal(db, args.path, args.symbol, deep=args.deep)
        return impact(db, args.paths or None, deep=args.deep)
    if action == "relay":
        from .relay import check, offer, read_packet

        if args.operation == "offer":
            return offer(db, args.path, args.key, args.ttl)
        return check(db, read_packet(sys.stdin.buffer), args.peer_branch)
    if action == "prs":
        return {"imported": import_pulls(db, read_json())}
    if action == "config":
        changes = None if sys.stdin.isatty() else read_json()
        if changes is not None:
            db.configure(changes)
        return db.config
    if action == "doctor":
        return {
            "version": __version__,
            "scope": db.scope,
            "project": db.repo.key[:12],
            "branch": db.repo.branch,
            "database": db.db.execute("PRAGMA quick_check").fetchone()[0],
            "journal": db.db.execute("PRAGMA journal_mode").fetchone()[0],
            "tree_count": len(db.repo.worktrees),
            "base_available": not db.repo.base_unavailable,
            "state_directory": str(db.path.parent),
            "config": db.config,
            "registered_clients": sorted({s["client"] for s in db.sessions()}),
            "python": sys.version.split()[0],
        }
    if action == "verify":
        from .validation import verify

        cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
        return verify(db, who, cmd, args.tag, args.context, args.share, redirect=args.json)
    raise ValueError("Use workmesh mcp with no additional flags")


def cli(argv):
    args = parser().parse_args(argv)
    try:
        with closing(Store(Repo(os.getcwd()))) as db:
            result = run_command(db, args)
        if args.json:
            print(encode(result))
        elif args.action in (None, "status"):
            print(text_status(result))
        elif args.action in {"plan", "update", "discuss", "origins", "inbox", "devices"} and sys.stdout.isatty():
            print(text_coordination(args.action, result))
        elif args.action in {"impact", "index", "inspect"} and sys.stdout.isatty():
            print(text_analysis(args.action, result))
        else:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        return result.get("returncode", 0)
    except (GitError, ValueError) as exc:
        print(f"Workmesh: {exc}", file=sys.stderr)
    except (OSError, sqlite3.Error):
        print(
            "Workmesh no pudo abrir el estado local. El proyecto sigue disponible. "
            "Consulta la guía de recuperación.",
            file=sys.stderr,
        )
    return 2
