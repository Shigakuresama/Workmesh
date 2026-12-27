#!/usr/bin/env python3
"""Entry point. Installed launchers use isolated Python without site packages."""

import os
import sys

sys.dont_write_bytecode = True
if os.name == "nt":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", newline="\n")
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))


def main():
    args = sys.argv[1:]
    if args[:1] == ["hook"]:
        try:
            from workmesh.hook import run

            run(args[1])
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
