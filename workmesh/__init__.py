"""Local coordination for coding agents in Git worktrees."""

import os
import sys
from pathlib import Path, PureWindowsPath

__version__ = "1.5.0"


def windows_command(python, home):
    """The py launcher may not know the interpreter that runs the hooks, as with uv."""
    python, home = PureWindowsPath(python), PureWindowsPath(home)
    if python.is_relative_to(home):
        python = "$HOME" / python.relative_to(home)
    return f'"{python.as_posix()}" -IBS "$HOME/.local/share/workmesh/start.py"'


def cli_command():
    """Portable equivalent for copyable examples in the hook and CLI."""
    return windows_command(sys.executable, Path.home()) if os.name == "nt" else "workmesh"
