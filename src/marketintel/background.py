"""Run one ``mi`` command with no window, for Windows Task Scheduler.

How it works
------------
* Task Scheduler starts this module with ``pythonw.exe``, the copy of Python that has **no
  console**. Started with ``python.exe`` (through ``cmd.exe``, as the tasks first were), every
  run put a black command window on the screen for as long as it lasted: one to two minutes,
  every fifteen minutes.
* A program without a console has nowhere to print: ``sys.stdout`` and ``sys.stderr`` are
  ``None``. So this module opens the log file itself, points both streams at it, and only then
  calls the normal command line (``cli.main``). The commands do not know the difference.
* It creates the log folder on every run. The script that registers the tasks cannot be relied
  on for that: started from inside a packaged app, a folder it makes under ``AppData`` lands in
  that app's private copy and does not exist for the task (found on 2026-12-07).
* A crash is written to the log as a traceback and becomes exit code 1, so Task Scheduler's
  "last result" still shows that something went wrong.

Usage::

    pythonw.exe -m marketintel.background --log C:\\path\\collect.log collect --source synthetic
"""

from __future__ import annotations

import argparse
import contextlib
import traceback
from collections.abc import Sequence
from pathlib import Path

from marketintel import cli


def run(command: Sequence[str], log_path: Path) -> int:
    """Run ``mi <command>`` with everything it prints appended to ``log_path``."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # buffering=1 writes each line as it is printed, so a run that is killed half-way still
    # leaves what it had said. errors="replace" keeps an odd character from stopping the run.
    with (
        log_path.open("a", encoding="utf-8", errors="replace", buffering=1) as log,
        contextlib.redirect_stdout(log),
        contextlib.redirect_stderr(log),
    ):
        try:
            return cli.main(list(command))
        except SystemExit as exc:
            # argparse leaves this way for --help (0) and for bad arguments (2).
            if exc.code is None:
                return 0
            if isinstance(exc.code, int):
                return exc.code
            print(exc.code)
            return 1
        except Exception:
            traceback.print_exc()
            return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="marketintel.background",
        description="Run one mi command without a window, writing its output to a log file.",
    )
    parser.add_argument("--log", required=True, type=Path, help="file to append the output to")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="the mi command and its options")
    args = parser.parse_args(argv)
    return run(args.command, args.log)


if __name__ == "__main__":
    raise SystemExit(main())
