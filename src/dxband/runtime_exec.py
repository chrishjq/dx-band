# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Re-enter the frozen application binary as a CLI helper process.

Packaged builds cannot rely on ``python -m`` / ``python -c``. Callers append
``--dx-band-exec`` plus a normal Python argv shape; this module runs that work
before the Qt UI starts.
"""

from __future__ import annotations

import os
import runpy
import sys
import traceback
from collections.abc import Sequence

EXEC_FLAG = "--dx-band-exec"


def _configure_exec_stdio() -> None:
    """Make helper processes use UTF-8 stdio and silence tqdm.

    On Windows the frozen binary binds ``sys.stdout``/``sys.stderr`` to the
    locale code page (GBK), while every parent reads child output as UTF-8.
    Non-ASCII tqdm bars (block characters) therefore either fail to write or
    decode into U+FFFD, which then breaks the worker's own GBK ``print``.
    """
    os.environ.setdefault("TQDM_DISABLE", "1")
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def maybe_handle_exec(argv: Sequence[str] | None = None) -> int | None:
    """Handle ``--dx-band-exec`` when present; otherwise return ``None``."""
    arguments = list(sys.argv if argv is None else argv)
    if len(arguments) < 2 or arguments[1] != EXEC_FLAG:
        return None
    return run_exec(arguments[2:])


def _exit_code(exc: SystemExit) -> int:
    if exc.code is None:
        return 0
    if isinstance(exc.code, int):
        return exc.code
    print(exc.code, file=sys.stderr)
    return 1


def run_exec(argv: Sequence[str]) -> int:
    _configure_exec_stdio()
    if not argv:
        print("dx-band: --dx-band-exec 缺少参数", file=sys.stderr)
        return 2

    try:
        if argv[0] == "-m":
            if len(argv) < 2:
                print("dx-band: -m 需要模块名", file=sys.stderr)
                return 2
            module = argv[1]
            sys.argv = [module, *argv[2:]]
            runpy.run_module(module, run_name="__main__")
            return 0

        if argv[0] == "-c":
            if len(argv) < 2:
                print("dx-band: -c 需要代码", file=sys.stderr)
                return 2
            sys.argv = ["-c", *argv[2:]]
            exec(argv[1], {"__name__": "__main__"})
            return 0

        script = argv[0]
        sys.argv = list(argv)
        runpy.run_path(script, run_name="__main__")
        return 0
    except SystemExit as exc:
        return _exit_code(exc)
    except Exception:
        # Return an exit status instead of letting PyInstaller pop up a GUI error dialog.
        traceback.print_exc(file=sys.stderr)
        return 1
