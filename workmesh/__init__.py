"""Local coordination for coding agents in Git worktrees."""

import os
import sys

__version__ = "1.3.1"


def cli_command():
    """Portable equivalent for copyable examples in the hook and CLI."""
    if os.name == "nt":
        return f'py -{sys.version_info.major}.{sys.version_info.minor} -IBS "$HOME/.local/share/workmesh/start.py"'
    return "workmesh"
