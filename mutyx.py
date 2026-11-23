#!/usr/bin/env python3
"""MutyX launcher.

Run the toolchain from a source checkout::

    python mutyx.py build hello.mtyx
    python mutyx.py run hello.mtyx
    python mutyx.py check hello.mtyx
    python mutyx.py version
    python mutyx.py help

After ``pip install -e .`` the same commands are available as ``mutyx``.
"""

from __future__ import annotations

import sys

from cli import main

if __name__ == "__main__":
    sys.exit(main())
