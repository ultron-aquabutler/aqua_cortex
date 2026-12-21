#!/usr/bin/env python3
"""Standalone entry point for the aqua-cortex CLI.

The canonical surface is the Hermes plugin:

    hermes aqua-cortex query "free-text question"

This script is the equivalent standalone invocation, kept for cron jobs and
for operators who do not want to install the plugin:

    python3 hermes_aqua_cortex.py query "free-text question"

Both paths share one implementation (``aqua_cortex_cli.py``), so the two
surfaces cannot drift. Exit codes: 0 healthy, 2 no hits, 3 degraded.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from aqua_cortex_cli import main  # noqa: E402  (sys.path mutation above)


if __name__ == "__main__":
    sys.exit(main())
