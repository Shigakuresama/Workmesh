"""Local Windows files and executables. Win32 bindings are loaded only on Windows."""

from __future__ import annotations

import ctypes as ct
import os
import re
import sys
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

# Reparse, offline, recall on open and recall on data access.
UNAVAILABLE = 0x400 | 0x1000 | 0x40000 | 0x400000
_DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])", re.IGNORECASE)
_SHORT = re.compile(r"~\d+(?:\.|$)")


def portable(name):
    return not re.search(r'[<>:"|?*\\]', name) and all(
        part
        and not part.endswith((" ", "."))
        and not _SHORT.search(part)
        and not _DEVICE.fullmatch(part.partition(".")[0].rstrip())
        for part in name.split("/")
    )


def system_cmd():
    kernel, _ = _libraries()
    value = ct.create_unicode_buffer(32768)
    n = kernel.GetSystemDirectoryW(value, len(value))
    if not 0 < n < len(value) or not re.fullmatch(r"[A-Za-z]:\\[A-Za-z0-9_.\\-]+", value.value):
        raise PermissionError("A local system command interpreter is required")
    return str(Path(value.value) / "cmd.exe")


def hook_commands(client, executable, script, *, interpreter=None):
    """Claude supports exec form. The other two clients use shell command strings."""
    if client == "claude":
        return {"command": executable, "args": ["-IBS", script, "hook", "claude"]}
    if client not in ("codex", "antigravity") or re.search(
        r'["%!&|<>^\x00-\x1f\x60$]', executable + script
    ):
        raise ValueError("Install Python and Workmesh under ordinary local paths.")
    # cmd /C strips a leading pair of quotes in several common invocations.
    # Start with an existence check so paths stay quoted with or without /S.
    command = f'if exist "{script}" "{executable}" -IBS "{script}" hook {client}'
    if client == "codex":
        # A configured PowerShell can also invoke this absolute native command.
        command = f"{interpreter or system_cmd()} /d /v:off /c " + command
    result = {"command": command}
    if client == "codex":
        result["commandWindows"] = command
    return result


def acl_safe(owner, user, grants):
    # Current user, Owner Rights, LocalSystem, built-in Administrators.
    return (
        bool(owner and user and grants)
        and owner == user
        and set(grants) <= {user, "S-1-3-4", "S-1-5-18", "S-1-5-32-544"}
    )


def only_reads(mask):
    # GENERIC_READ, GENERIC_EXECUTE and the file rights that both of them map to.
    return not mask & ~0xA01200A9


P = ct.c_void_p
D = ct.c_uint32
W = ct.c_wchar_p


@lru_cache(maxsize=1)
def _libraries():
    if sys.version_info < (3, 13):
        raise OSError("Windows requires Python 3.13 or later for private directories")
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    security = ct.WinDLL("advapi32", use_last_error=True)
    pp = ct.POINTER(P)
    for fn, types, returns in (
        (kernel.ReplaceFileW, [W, W, W, D, P, P], ct.c_int),
        (kernel.GetSystemDirectoryW, [W, D], D),
        (kernel.GetDriveTypeW, [W], D),
        (kernel.GetFileAttributesW, [W], D),
        (kernel.CloseHandle, [P], ct.c_int),
        (kernel.LocalFree, [P], P),
        (kernel.CreateFileW, [W, D, D, P, D, D, P], P),
        (kernel.GetFinalPathNameByHandleW, [P, W, D, D], D),
        (security.OpenProcessToken, [P, D, pp], ct.c_int),
        (security.GetTokenInformation, [P, ct.c_int, P, D, ct.POINTER(D)], ct.c_int),
        (security.GetNamedSecurityInfoW, [W, D, D, pp, pp, pp, pp, pp], D),
        (security.GetAclInformation, [P, P, D, D], ct.c_int),
        (security.GetAce, [P, D, pp], ct.c_int),
        (security.ConvertSidToStringSidW, [P, pp], ct.c_int),
    ):
        fn.argtypes = types
        fn.restype = returns
    return kernel, security


def _require(ok):
    if not ok:
        raise ct.WinError(ct.get_last_error())


def _sid(ptr):
    kernel, security = _libraries()
    dest = P()
    _require(security.ConvertSidToStringSidW(ptr, ct.byref(dest)))
    try:
        return ct.wstring_at(dest.value)
    finally:
        kernel.LocalFree(dest)


@lru_cache(maxsize=1)
def elevated():
    kernel, security = _libraries()
    token = P()
    _require(security.OpenProcessToken(P(-1), 8, ct.byref(token)))
    try:
        size, flag = D(), D()
        _require(
            security.GetTokenInformation(token, 20, ct.byref(flag), ct.sizeof(flag), ct.byref(size))
        )
        return bool(flag.value)
    finally:
        kernel.CloseHandle(token)


@lru_cache(maxsize=1)
def _user():
    kernel, security = _libraries()
    token = P()
    _require(security.OpenProcessToken(P(-1), 8, ct.byref(token)))  # TOKEN_QUERY
    try:
        size = D()
        data = ct.create_string_buffer(1024)
        _require(security.GetTokenInformation(token, 1, data, len(data), ct.byref(size)))
        return _sid(P.from_buffer(data))
    finally:
        kernel.CloseHandle(token)


def private(path, *, readers=False):
    """Validate actual ownership and DACL. Never repair another user's permissions.

    Client settings can be readable by others, as with the group that the Codex
    sandbox adds to a profile. With readers, only a right to change them is refused.
    """
    kernel, security = _libraries()
    owner, acl, desc = P(), P(), P()
    rc = security.GetNamedSecurityInfoW(
        str(path), 1, 5, ct.byref(owner), None, ct.byref(acl), None, ct.byref(desc)
    )
    if rc:
        raise ct.WinError(rc)
    try:
        if not acl or not owner:
            raise PermissionError("A private DACL and owner are required")
        size = (D * 3)()  # ACL_SIZE_INFORMATION
        _require(security.GetAclInformation(acl, size, ct.sizeof(size), 2))
        grants = []
        for n in range(size[0]):
            ace = P()
            _require(security.GetAce(acl, n, ct.byref(ace)))
            kind = ct.c_ubyte.from_address(ace.value).value
            if kind == 1:  # ACCESS_DENIED_ACE does not grant access
                continue
            if kind != 0 or ct.c_uint16.from_address(ace.value + 2).value < 16:
                raise PermissionError("Unknown access control entry")
            # ACCESS_ALLOWED_ACE consists of a four-byte header, mask and inline SID.
            if readers and only_reads(D.from_address(ace.value + 4).value):
                continue
            grants.append(_sid(ace.value + 8))
        if not acl_safe(_sid(owner), _user(), grants):
            raise PermissionError("Expected a private Workmesh access list")
    finally:
        kernel.LocalFree(desc)


def local(path, *, missing=False):
    """Reject network paths before resolving them, including mapped drives and junctions."""
    kernel, _ = _libraries()
    if not path.is_absolute() or not re.fullmatch(r"[a-zA-Z]:", path.drive) or ".." in path.parts:
        raise PermissionError("Absolute path on a local drive required")
    if kernel.GetDriveTypeW(path.anchor) not in (3, 6):
        raise PermissionError("A local fixed disk is required")
    for component in (*reversed(path.parents), path):
        attrs = kernel.GetFileAttributesW(str(component))
        if attrs == 0xFFFFFFFF:
            if missing and ct.get_last_error() in (2, 3):
                return
            raise ct.WinError(ct.get_last_error())
        if attrs & UNAVAILABLE:
            raise PermissionError("Linked or offline files are out of scope")


def open_source(path):
    """Validate the final path of the actual open handle before reading a byte."""
    import msvcrt

    local(path)
    kernel, _ = _libraries()
    # OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_OPEN_NO_RECALL
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x00200000 | 0x00100000, None)
    _require(handle not in (None, P(-1).value))
    try:
        buf = ct.create_unicode_buffer(32768)
        n = kernel.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
        if not 0 < n < len(buf) or Path(buf.value.removeprefix("\\\\?\\")) != path:
            raise PermissionError("Source path changed")
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        handle = None  # descriptor owns it now
        return fd
    finally:
        if handle is not None:
            kernel.CloseHandle(handle)


@contextmanager
def installation_lock(directory):
    # Exclusive create and delete-on-close. A crashed installer cannot retain a lease.
    kernel, _ = _libraries()
    path = directory / "install.lock"
    handle = kernel.CreateFileW(str(path), 0x40000000 | 0x10000, 0, None, 1, 0x04000000 | 0x100, None)
    _require(handle not in (None, P(-1).value))
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


def replace(destination, temporary):
    """Merge security metadata when replacing an existing client configuration."""
    kernel, _ = _libraries()
    # Supplying a same-volume backup prevents the documented loss of the
    # original file on ERROR_UNABLE_TO_MOVE_REPLACEMENT (1176). On 1177,
    # the original has already been renamed. Never overwrite a third writer.
    backup = Path(str(temporary) + ".previous")
    if os.path.lexists(backup):
        raise FileExistsError("Conflicting recovery file")
    try:
        _require(kernel.ReplaceFileW(str(destination), str(temporary), str(backup), 0, None, None))
    except OSError:
        if os.path.lexists(backup) and not os.path.lexists(destination):
            # Windows rename refuses to overwrite a destination created in this gap.
            os.rename(backup, destination)
        raise
    # The caller must record the completed replacement before attempting cleanup.
    return backup


@lru_cache(maxsize=8)
def executable(name, path):
    """Resolve a real .exe on an absolute PATH. Never implicitly search the working directory."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.exe", name, re.IGNORECASE):
        raise ValueError("A native executable is required")
    here = Path.cwd()
    for directory in path.split(os.pathsep):
        folder = Path(directory.strip('"'))
        if not folder.is_absolute() or folder == here:
            continue
        candidate = folder / name
        try:
            local(candidate)
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    raise FileNotFoundError("No local executable found on PATH")
