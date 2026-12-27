"""Metadata boundary. No transcripts, code bodies or shell commands in the ledger."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path

SKIP_DIRS = frozenset(
    [
        ".git",
        ".hg",
        ".svn",
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".next",
        ".turbo",
        ".nuxt",
        "dist",
        "build",
        "target",
        "vendor",
        "coverage",
        ".scratch",
        ".history",
        ".idea",
        ".vscode",
        ".codex",
        ".claude",
        ".gemini",
        ".agents",
        ".t3",
        ".env",
        ".direnv",
        ".terraform",
    ]
)
SENSITIVE = re.compile(
    r"(^|[._-])(env|private|id_rsa|id_ed25519|secrets?|credentials?|tokens?|passwords?|"
    r"passwd|kubeconfig|authinfo|netrc|pypirc|npmrc|keychain|keystore|cookies?|"
    r"transcripts?|handoff|service[-_]?account)([._-]|$)|"
    r"\.(?:pem|key|cert|crt|p12|pfx|jks|der|kdbx|sqlite3?|db|log|har|jsonl|tfstate)$",
    re.IGNORECASE,
)
_SECRET_PREFIX = (
    r"(?i)(?:\b(?:bearer|basic)\s+\S+|(?:token|key|pwd|pass(?:word)?|secret|cookie|auth(?:orization)?)"
    r"[\w.-]*\s*[:=]\s*\S|(?:https?|ssh|postgres(?:ql)?|mysql|redis|mongodb)://\S+|"
    # Short matches need a boundary (task-*, walkthroughs_*). A long key
    # fragment still counts even when pasted directly into another word.
    r"-----BEGIN|(?:sk[-_]|gh[pousr]_)[a-z0-9_-]{32,}|"
    r"(?:(?<![a-z0-9])(?:sk[-_]|gh[pousr]_)|github_pat_|xox[baprs]-|AKIA|AIza|eyJ)[a-z0-9_./+=-]{8,}|"
    r"[\w.+-]+@[\w.-]+\.\w+"
)
SECRET = re.compile(_SECRET_PREFIX + r"|[a-z0-9_+=]{44,})")
_EXPLICIT_SECRET = re.compile(_SECRET_PREFIX + ")")
_MIGRATION_SLUG = re.compile(r"[0-9]{8,20}(?:_[a-z0-9]{1,28}){3,}\.sql")
UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]")
MAX_FILE = 192 * 1024
# Only a file named by a plan or an edit can use this larger fingerprint budget.
MAX_WATCHED = 1024 * 1024
DATALESS = 0x40000000  # SF_DATALESS on Darwin


def digest(*values) -> str:
    h = hashlib.sha256()
    for value in values:
        data = value if isinstance(value, bytes) else str(value).encode("utf8", "surrogateescape")
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)
    return h.hexdigest()


def encode(value) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=True)


# Defensive hints for user-supplied summaries. No filter can certify arbitrary text.
_PRIVATE_NOTE = re.compile(
    r"\b(?:contrase[ñn]a|clave de acceso|c[oó]digo de acceso|direcci[oó]n|domicilio|tel[eé]fono)"
    r"\s*(?:[:=]\s*\S|\+?\d{7,})"
    r"|(?<![\w.])(?<!epoch )(?<!epoch=)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?![\w.])"
    r"|\b\d{1,6}\s+(?:[\w.'-]{1,32}\s+){1,6}(?:st(?:reet)?|ave(?:nue)?|rd|road|blvd|boulevard|dr(?:ive)?|ln|lane|(?<!same )(?<!this )way|court|ct)\b"
    r"|\b(?:calle|avenida|paseo|carretera)\s+(?:[\w.'-]{1,32}\s+){1,5}#?\d{1,6}\b",
    re.IGNORECASE,
)


def public_note(text: str, limit=240) -> str:
    if (
        not isinstance(text, str)
        or len(text) > limit
        or UNSAFE.search(text)
        or SECRET.search(text)
        or _PRIVATE_NOTE.search(text)
        or not text.strip()
    ):
        raise ValueError("Use a short, single-line, non-sensitive description.")
    return " ".join(text.split())


def label(text: str) -> str:
    if not text or UNSAFE.search(text) or SECRET.search(text) or len(text) > 180:
        return "redacted-" + digest(text)[:12]
    return text


SESSION_PATH = re.compile(r"(?:^|[._-])sessions?(?:[._-]|$)", re.IGNORECASE)
SESSION_SOURCE = re.compile(
    r"\.(?:[cm]?[jt]sx?|pyi?|rb|rs|go|java|cs|kt|swift|php|dart|vue|svelte|sql)$", re.IGNORECASE
)


def _sensitive_name(name):
    if not SECRET.search(name):
        return False
    # A dated, descriptive SQL migration can exceed the opaque token length.
    # Retain explicit credential patterns, sensitive segments and directory checks.
    folder, _, base = name.rpartition("/")
    return not (
        "migrations" in folder.split("/")
        and _MIGRATION_SLUG.fullmatch(base)
        and not _EXPLICIT_SECRET.search(name)
        and not SECRET.search(folder)
    )


def allowed_name(name: str) -> bool:
    if os.name == "nt":
        from .windows import portable

        if not name or not portable(name):
            return False
    if (
        not name
        or name.startswith("/")
        or len(name) > 500
        or "\\" in name
        or UNSAFE.search(name)
        or _sensitive_name(name)
        or (not SESSION_SOURCE.search(name) and any(SESSION_PATH.search(p) for p in name.split("/")))
    ):
        return False
    return all(
        p not in ("", ".", "..") and p.lower() not in SKIP_DIRS and not SENSITIVE.search(p)
        for p in name.split("/")
    )


def safe_path(root: Path, raw, cwd: Path | None = None) -> str | None:
    """Accept new/deleted paths, refusing symlinks even in parent components."""
    try:
        path = Path(raw)
        if ".." in path.parts:
            return None
        name = ((cwd or root) / path).relative_to(root).as_posix()
        if not allowed_name(name):
            return None
        if os.name == "nt":
            from .windows import local

            local(root / name, missing=True)
        p = root
        for part in name.split("/"):
            p = p / part
            if p.is_symlink():
                return None
        return name
    except (OSError, TypeError, ValueError):
        return None


def unavailable(st) -> bool:
    if getattr(st, "st_file_attributes", 0):
        from .windows import UNAVAILABLE

        if st.st_file_attributes & UNAVAILABLE:
            return True
    return not stat.S_ISREG(st.st_mode) or bool(getattr(st, "st_flags", 0) & DATALESS)


def read_file(root: Path, name: str, limit=MAX_FILE) -> bytes | None:
    """Open relative to pinned directories. Avoid following a concurrent symlink swap."""
    if not allowed_name(name):
        return None
    parent = None
    try:
        if os.name == "nt":
            from .windows import local, open_source

            path = root / name
            local(path)
            initial = path.lstat()
        else:
            dirs = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            parent = os.open(root, dirs)
            *parts, leaf = name.split("/")
            for part in parts:
                child = os.open(part, dirs, dir_fd=parent)
                os.close(parent)
                parent = child
            initial = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
        if unavailable(initial) or initial.st_size > limit:
            return None
        fd = (
            open_source(path)
            if os.name == "nt"
            else os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        )
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(fd)
            if unavailable(opened) or not os.path.samestat(initial, opened):
                return None
            data = stream.read(limit + 1)
            final = os.fstat(fd)
            if (
                len(data) == final.st_size <= limit
                and opened.st_mtime_ns == final.st_mtime_ns
                and opened.st_ctime_ns == final.st_ctime_ns
            ):
                return data
    except (ValueError, OSError):
        return None
    finally:
        if parent is not None:
            os.close(parent)
    return None


def current_stamp(root, path):
    data = read_file(root, path, limit=MAX_WATCHED)
    if data is not None:
        return digest(data)
    return None if (root / path).exists() else "missing"
