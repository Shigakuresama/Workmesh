"""Additive installation with scoped ownership and rollback, without copying secrets."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import __version__
from .adapters import CLIENTS, registration
from .git import GitError, Repo
from .privacy import digest
from .state import private_dir

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = {
    "codex": ".codex/hooks.json",
    "claude": ".claude/settings.json",
    "antigravity": ".gemini/config/hooks.json",
}
SKILLS = {"codex": ".agents", "antigravity": ".gemini/config", "claude": ".claude"}
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[{}\[\]:,]|[^\s{}\[\]:,"]+')


class Conflict(Exception):
    pass


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise Conflict("La configuración contiene claves JSON repetidas.")
        result[k] = v
    return result


def parse(raw):
    doc = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(doc, dict):
        raise Conflict("Se esperaba un objeto JSON.")
    return doc


def readable(base, path, *, publishing=None):
    if ".." in path.parts or not path.is_relative_to(base):
        raise Conflict("Ruta fuera de la instalación.")
    if os.name == "nt":
        from .windows import local

        local(path, missing=True)
    for p in (path, *path.parents):
        if p == base:
            break
        if p.is_symlink():
            raise Conflict(f"Se conserva el enlace existente en {p}.")
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    if publishing is not None and (
        publishing.parent != path.parent or not os.path.samestat(s, publishing.lstat())
    ):
        raise Conflict(f"Otro proceso actualizó {path}.")
    if (
        not stat.S_ISREG(s.st_mode)
        or (os.name != "nt" and s.st_uid != os.getuid())
        or s.st_nlink != (2 if publishing is not None else 1)
        or s.st_size > 4 << 20
    ):
        raise Conflict(f"Se conserva el archivo no administrado en {path}.")
    if os.name == "nt":
        from .windows import open_source, private

        if base != ROOT:
            private(path, readers=True)
        with os.fdopen(open_source(path), "rb") as stream:
            if not os.path.samestat(s, os.fstat(stream.fileno())):
                raise Conflict("El archivo cambió durante la lectura.")
            return stream.read((4 << 20) + 1)
    return path.read_bytes()


def _layout(raw):
    """Keep whitespace offsets only, never a private settings snapshot."""
    if raw is None:
        return {"absent": True}
    text = raw.decode("utf-8")
    last, whitespace = 0, {}
    for index, match in enumerate(TOKEN.finditer(text)):
        if match.start() > last:
            whitespace[index] = text[last : match.start()]
        last = match.end()
    return {"digest": digest(raw), "spaces": whitespace, "end": text[last:]}


def _serialize(data, previous=None):
    end = "\n" if previous is None or previous.endswith(b"\n") else ""
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + end).encode()


def _restore(data, layout, previous):
    if layout.get("absent") and not data:
        return None
    if "spaces" in layout:
        spaces = layout["spaces"]
        tokens = TOKEN.findall(json.dumps(data, ensure_ascii=False, allow_nan=False))
        formatted = "".join(spaces.get(str(i), "") + t for i, t in enumerate(tokens)) + layout["end"]
        raw = formatted.encode()
        if digest(raw) == layout.get("digest") and parse(raw) == data:
            return raw
    return _serialize(data, previous)


def _refers_to_launcher(entry, launcher):
    if isinstance(entry, dict):
        return any(_refers_to_launcher(v, launcher) for v in entry.values())
    if isinstance(entry, list):
        return any(_refers_to_launcher(v, launcher) for v in entry)
    return isinstance(entry, str) and (str(launcher) in entry or shlex.quote(str(launcher)) in entry)


def _hook_merge(raw, client, launcher, old, remove):
    if remove and raw is None:
        return None, old
    data = parse(raw) if raw is not None else {}
    if os.name == "nt":
        from .windows import hook_commands

        fields = hook_commands(client, sys.executable, str(launcher))
        groups = registration(client, fields["command"])
        for handlers in groups.values():
            for entry in handlers:
                for command in entry.get("hooks", [entry]):
                    command.update(fields)
    else:
        command = shlex.quote(str(launcher)) + " hook " + client
        groups = registration(client, command)
    key = "workmesh" if client == "antigravity" else "hooks"
    previous = data.get(key, {})
    if not isinstance(previous, dict):
        raise Conflict(f"Formato de hooks incompatible en {client}.")
    if client == "antigravity" and key in data and not old:
        raise Conflict("Ya existe un grupo workmesh de Antigravity ajeno al instalador.")
    info = old or {
        "layout": _layout(raw),
        "had_root": key in data,
        "existing": list(previous),
        "groups": groups,
    }
    positions = {}
    for name, ours in info["groups"].items():
        values = previous.get(name, [])
        if not isinstance(values, list):
            raise Conflict(f"Formato incompatible en {client}, evento {name}.")
        for item in ours:
            if old and item in values:
                positions.setdefault(name, values.index(item))
                values.remove(item)
            elif not old and item in values:
                raise Conflict(f"Ya existe un hook sin recibo en {client}.")
        if _refers_to_launcher(values, launcher):
            raise Conflict(f"El hook de {client} se editó a mano. Se conserva su configuración.")
        if not values and name not in info["existing"]:
            previous.pop(name, None)
    if not remove:
        for name, entries in groups.items():
            others = previous.setdefault(name, [])
            pos = positions.get(name, len(others))
            others[pos:pos] = entries
        info = dict(info, groups=groups)
    if previous or info["had_root"]:
        data[key] = previous
    else:
        data.pop(key, None)
    if remove:
        return _restore(data, info["layout"], raw), info
    return (_serialize(data, raw) if raw is None or data != parse(raw) else raw), info


def _atomic(base, path, before, after, mode):
    if readable(base, path) != before:
        raise Conflict(f"Cambió {path} durante la instalación. Se conservó el cambio.")
    if after is None:
        if before is not None:
            path.unlink()
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".workmesh-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(after)
            out.flush()
            os.fsync(out.fileno())
            if os.name != "nt":
                os.fchmod(out.fileno(), mode)
        if readable(base, path) != before:
            raise Conflict(f"Otro proceso actualizó {path}.")
        if os.name == "nt":
            from .windows import private, replace

            private(Path(tmp), readers=True)
            if before is not None:
                return replace(path, tmp)
            else:
                os.rename(tmp, path)
        elif before is None:
            # Publish a fully written new file only if the name is still free.
            try:
                os.link(tmp, path)
            except FileExistsError as exc:
                raise Conflict(f"Otro proceso creó {path}.") from exc
            return Path(tmp)
        else:
            os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _apply(base, operations):
    completed = []
    pending = None
    try:
        for path, before, after, oldmode, mode in operations:
            pending = _atomic(base, path, before, after, mode)
            completed.append((path, before, after, oldmode))
            if pending is not None:
                pending.unlink()
                pending = None
    except BaseException:
        failures = []
        for path, before, after, oldmode in reversed(completed):
            try:
                # A failed POSIX unlink leaves exactly our two links to the new
                # file. Never accept an unrelated hard link for a rollback.
                if before is None and pending is not None:
                    if readable(base, path, publishing=pending) == after:
                        path.unlink()
                elif readable(base, path) == after:
                    backup = _atomic(base, path, after, before, oldmode)
                    if backup is not None:
                        backup.unlink()
            except (OSError, Conflict) as exc:
                # A locked recovery file must not prevent independent restorations.
                failures.append(exc)
            pending = None
        if failures:
            raise Conflict("Reversión incompleta. Revisa los archivos de recuperación.") from failures[0]
        raise


@contextmanager
def lock(directory, dry):
    if dry:
        yield
        return
    private_dir(directory)
    if os.name == "nt":
        from .windows import installation_lock

        with installation_lock(directory):
            yield
        return
    import fcntl

    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def distribution():
    files = [
        ROOT / "run.py",
        ROOT / "setup.py",
        ROOT / "skills/workmesh/SKILL.md",
        *sorted((ROOT / "workmesh").glob("*.py")),
    ]
    return {p.relative_to(ROOT).as_posix(): readable(ROOT, p) for p in files}


PROFILE_DIR = ".t3/userdata/providers/antigravity"


def _linked(base, config):
    """T3 links the MCP settings. On Windows it copies them and lists the shared skills folder."""
    shared = base / ".gemini/config"
    if os.name != "nt":
        marker, target = config / "mcp_config.json", shared / "mcp_config.json"
        return target.is_file() and marker.is_symlink() and marker.resolve() == target.resolve()
    raw = readable(base, config / "skills.json")
    entries = parse(raw).get("entries") if raw else None
    return isinstance(entries, list) and any(
        isinstance(e, dict) and Path(str(e.get("path"))) == shared / "skills" for e in entries
    )


def linked_profiles(base):
    """Only include real, linked Antigravity profiles. Never read or modify MCP settings."""
    root = base / PROFILE_DIR
    if root.resolve() != root:
        return {}
    return {
        config.parent.name: config
        for config in root.glob("*/config")
        if re.fullmatch("[a-f0-9]{64}", config.parent.name)
        and config.resolve() == config
        and _linked(base, config)
    }


def shared_folders(projects):
    """Every worktree of a project has the same common directory."""
    try:
        return sorted({str(Repo(Path(p)).common) for p in projects})
    except (GitError, OSError) as exc:
        raise Conflict("Indica con --project la carpeta de un proyecto Git.") from exc


def claude_folder(base, folder):
    """A separate Claude account keeps its settings and skills in its own CLAUDE_CONFIG_DIR."""
    path = Path(folder).absolute()
    if (
        not path.is_dir()
        or path.resolve() != path
        or not path.is_relative_to(base)
        or path in (base, base / ".claude")
    ):
        raise Conflict("Indica con --claude-profile la carpeta de otra cuenta de Claude de tu usuario.")
    return path.relative_to(base).as_posix()


def manage(
    action, clients=None, dry=False, linked_antigravity=False, projects=None, claude_profiles=None
):
    base = Path.home()
    if os.name == "nt":
        from .windows import elevated, local

        if elevated():
            raise Conflict("Usa una terminal normal de tu usuario en Windows, sin elevación.")
        local(base)
    base = base.resolve()
    folder = base / ".local/share/workmesh"
    launcher = folder / "start.py" if os.name == "nt" else base / ".local/bin/workmesh"
    receipt = folder / "install.json"
    remove = action == "uninstall"
    readable(base, receipt)
    with lock(folder, dry or action == "status" or (remove and not folder.exists())):
        original = readable(base, receipt)
        old = parse(original) if original else {}
        if action == "update" and not old:
            raise Conflict("No hay instalación local. Usa install.")
        if (remove or action == "status") and not old:
            return {"installed": False}
        previous = old.get("clients", {})
        if clients and (remove or action == "status"):
            raise Conflict("Usa --clients solo para instalar o ampliar la selección.")
        if projects and action not in ("install", "update"):
            raise Conflict("Usa --project solo para instalar o actualizar.")
        scope = shared_folders(projects) if projects else old.get("projects", [])
        selected = list(dict.fromkeys(clients or list(previous) or CLIENTS))
        if set(selected) - set(CLIENTS):
            raise Conflict("Cliente desconocido.")
        selected = sorted(set(previous) | set(selected))
        previous_accounts = old.get("claude_profiles", {})
        if claude_profiles and ("claude" not in selected or action not in ("install", "update")):
            raise Conflict("Selecciona Claude al instalar o actualizar otras cuentas.")
        named = {claude_folder(base, p) for p in claude_profiles or []}
        accounts = {key: base / key for key in sorted({*previous_accounts, *named})}
        if action in ("install", "update") and not all(p.is_dir() for p in accounts.values()):
            raise Conflict("Falta la carpeta de una cuenta de Claude. Desinstala antes de continuar.")
        previous_profiles = old.get("antigravity_profiles", {})
        if linked_antigravity and ("antigravity" not in selected or action not in ("install", "update")):
            raise Conflict("Selecciona Antigravity al instalar o actualizar los perfiles enlazados.")
        if any(not re.fullmatch("[a-f0-9]{64}", key) for key in previous_profiles):
            raise Conflict("Perfil de Antigravity desconocido.")
        discovered = linked_profiles(base) if previous_profiles or linked_antigravity else {}
        managed = {key: base / PROFILE_DIR / key / "config" for key in previous_profiles}
        if linked_antigravity:
            managed.update(discovered)
        if action in ("install", "update") and set(managed) - set(discovered):
            raise Conflict(
                "Cambió el vínculo del perfil de Antigravity. Revisa la instalación antes de actualizar."
            )
        profiles = {}
        builds = old.get("builds", {})
        owned = old.get("owned", {})
        info = {}
        operations = []

        def plan(path, after, mode=0o600, *, expected=None, config=False):
            before = readable(base, path)
            if config and before != expected:
                raise Conflict(f"Cambió {path}.")
            if not config and before is not None and digest(before) != expected:
                raise Conflict(f"No se reemplazará un archivo ajeno o modificado en {path}.")
            if after == before:
                return
            oldmode = stat.S_IMODE(path.stat().st_mode) if before is not None else mode
            operations.append((path, before, after, oldmode, oldmode if config else mode))

        for path, stamp in owned.items():
            item = base / path
            if item not in (
                launcher,
                base / ".agents/skills/workmesh/SKILL.md",
                base / ".claude/skills/workmesh/SKILL.md",
                base / ".gemini/config/skills/workmesh/SKILL.md",
                *(folder / "skills/workmesh/SKILL.md" for folder in managed.values()),
                *(folder / "skills/workmesh/SKILL.md" for folder in accounts.values()),
            ):
                raise Conflict("Ruta desconocida en el recibo.")
            raw = readable(base, item)
            if raw is not None and digest(raw) != stamp:
                raise Conflict(f"Se conserva la edición manual de {item}.")
        for relative, stamp in builds.items():
            path = base / relative
            if not path.is_relative_to(folder / "releases"):
                raise Conflict("Versión fuera de su carpeta.")
            content = readable(base, path)
            if content is not None and digest(content) != stamp:
                raise Conflict(f"Se conserva la versión modificada en {path}.")
        cfg = []
        for client in selected:
            path = base / CONFIGS[client]
            raw = readable(base, path)
            after, info[client] = _hook_merge(raw, client, launcher, previous.get(client), remove)
            if raw != after:
                cfg.append((path, raw, after))
        for key, config in managed.items():
            path = config / "hooks.json"
            raw = readable(base, path)
            after, profiles[key] = _hook_merge(
                raw, "antigravity", launcher, previous_profiles.get(key), remove
            )
            if raw != after:
                cfg.append((path, raw, after))
        registered = {}
        for key, account in accounts.items():
            path = account / "settings.json"
            raw = readable(base, path)
            after, registered[key] = _hook_merge(
                raw, "claude", launcher, previous_accounts.get(key), remove
            )
            if raw != after:
                cfg.append((path, raw, after))
        if action == "status":
            missing = [s for s in list(owned) + list(builds) if not (base / s).is_file()]
            return {
                "installed": True,
                "version": old["version"],
                "clients": selected,
                "linked_antigravity": len(managed),
                "intact": not cfg and not missing and set(managed) <= set(discovered),
                "missing": missing,
                "projects": scope or "all",
                "claude_profiles": list(accounts),
                "launcher": str(launcher),
            }
        if not remove:
            src = distribution()
            build = digest(*(digest(k, v) for k, v in sorted(src.items())))[:20]
            release = folder / "releases" / build
            for filename, data in src.items():
                target = release / filename
                key = target.relative_to(base).as_posix()
                plan(target, data, expected=builds.get(key))
                builds[key] = digest(data)
            limit = json.dumps(scope)
            if os.name == "nt":
                command = (
                    f"import runpy\nrunpy.run_path({str(release / 'run.py')!r}, run_name='__main__')\n"
                )
                if scope:
                    command = f"import os\nos.environ['WORKMESH_PROJECTS'] = {limit!r}\n" + command
            else:
                cmd = shlex.join([sys.executable, "-IBS", str(release / "run.py")])
                export = f"export WORKMESH_PROJECTS={shlex.quote(limit)}\n" if scope else ""
                command = "#!/bin/sh\n" + export + "exec " + cmd + ' "$@"\n'
            runtime = {launcher: command.encode()}
            skill = src["skills/workmesh/SKILL.md"]
            for kind in selected:
                runtime[base / SKILLS[kind] / "skills/workmesh/SKILL.md"] = skill
            # A linked profile on Windows already reads the shared skills folder.
            for config in (*(managed.values() if os.name != "nt" else ()), *accounts.values()):
                runtime[config / "skills/workmesh/SKILL.md"] = skill
            for path, data in runtime.items():
                key = path.relative_to(base).as_posix()
                plan(path, data, 0o700 if path == launcher else 0o600, expected=owned.get(key))
                owned[key] = digest(data)
        for path, raw, after in cfg:
            plan(path, after, expected=raw, config=True)
        if remove:
            for path, stamp in {**owned, **builds}.items():
                plan(base / path, None, expected=stamp)
            new = None
        else:
            new = _serialize(
                {
                    "version": __version__,
                    "build": build,
                    "owned": owned,
                    "builds": builds,
                    "clients": info,
                    "antigravity_profiles": profiles,
                    **({"projects": scope} if scope else {}),
                    **({"claude_profiles": registered} if registered else {}),
                }
            )
        plan(receipt, new, expected=digest(original) if original is not None else None)
        if not dry:
            _apply(base, operations)
            if remove:
                empty = {
                    p.parent
                    for p, _, _, _, _ in operations
                    if p.is_relative_to(folder) or p.name == "SKILL.md"
                }
                for path in tuple(empty):
                    if path.is_relative_to(folder / "releases"):
                        empty.update(parent for parent in path.parents if parent.is_relative_to(folder))
                for path in sorted(empty, key=lambda p: len(p.parts), reverse=True):
                    if path.is_dir() and not any(path.iterdir()):
                        path.rmdir()
        return {
            "action": action,
            "dry_run": dry,
            "clients": selected,
            "version": __version__,
            "writes": len(operations),
            "linked_antigravity": len(managed),
            "launcher": str(launcher),
            "state_preserved": True,
        }


def main():
    p = argparse.ArgumentParser(description="Instalar Workmesh sin sustituir el harness del proyecto")
    p.add_argument("action", choices=["install", "update", "status", "uninstall"])
    p.add_argument("--clients", nargs="+", choices=CLIENTS)
    p.add_argument(
        "--project",
        nargs="+",
        metavar="CARPETA",
        help="Activar Workmesh solo en estos proyectos Git y sus worktrees",
    )
    p.add_argument(
        "--claude-profile",
        nargs="+",
        metavar="CARPETA",
        help="Incluir otras cuentas de Claude con su propia CLAUDE_CONFIG_DIR",
    )
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--linked-antigravity",
        action="store_true",
        help="Incluir solo los perfiles locales de Antigravity enlazados por T3",
    )
    args = p.parse_args()
    try:
        print(
            json.dumps(
                manage(
                    args.action,
                    args.clients,
                    args.dry_run,
                    args.linked_antigravity,
                    args.project,
                    args.claude_profile,
                ),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except Conflict as exc:
        print(str(exc), file=sys.stderr)
    except PermissionError:
        print(
            "Se necesita un perfil local privado de tu usuario con permisos de lectura y escritura. Conserva la configuración original.",
            file=sys.stderr,
        )
    except (ValueError, TypeError, KeyError, OSError):
        print(
            "Configuración incompatible, en uso o inaccesible. No se forzó la instalación.",
            file=sys.stderr,
        )
    return 1
