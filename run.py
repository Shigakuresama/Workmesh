#!/usr/bin/env python3
"""Entry point. Installed launchers use isolated Python without site packages."""

import json
import os
import sys
import time

ARRIVED = time.time()

sys.dont_write_bytecode = True
if os.name == "nt":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", newline="\n")
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))


INPUT_LIMIT = 2 << 20


def quiet(data):
    """Most terminal commands only read. They leave here, before Git or the ledger load."""
    if b"PostToolUse" not in data or len(data) > INPUT_LIMIT:
        return False
    from workmesh.shell import SHELLS, ran

    try:
        payload = json.loads(data)
        return payload["tool_name"] in SHELLS and not ran("claude", payload)
    except (ValueError, KeyError, TypeError, RecursionError):
        return False


def main():
    args = sys.argv[1:]
    if args[:1] == ["hook"]:
        try:
            data = sys.stdin.buffer.read(INPUT_LIMIT + 1)
            if quiet(data):
                print("{}")
                return 0
            from workmesh.hook import run

            run(args[1], data, ARRIVED)
        except (
            ImportError,
            SyntaxError,
            LookupError,
            TypeError,
            ValueError,
            RuntimeError,
            OSError,
            AttributeError,
            OverflowError,
        ):
            # Last boundary, including malformed input and incomplete installations.
            print("{}")
        return 0
    if args[:1] == ["_refresh"]:
        from workmesh.hook import refresh

        refresh(*args[1:])
        return 0
    if args == ["mcp"]:
        from workmesh.mcp import serve

        serve()
        return 0
    from workmesh.cli import cli

    return cli(args)


if __name__ == "__main__":
    raise SystemExit(main())
