#!/usr/bin/env python3
"""Install, update or remove a private Workmesh distribution."""

import os
import sys

sys.dont_write_bytecode = True
if os.name == "nt":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", newline="\n")
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from workmesh.install import main

if __name__ == "__main__":
    raise SystemExit(main())
