"""Write the side-by-side report of two runs (normally v1, then v2).

Usage::

    py -m uv run python -m evals.compare evals/reports/<v1 run>.json evals/reports/<v2 run>.json

Reads only the public JSON reports (ids, no names) and writes
``evals/reports/compare-<run a>-vs-<run b>.md``. See :func:`evals.report.compare_reports`.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from evals.report import REPORTS_DIR, write_comparison


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.compare", description=__doc__.split("\n")[0]
    )
    parser.add_argument("first", type=Path, help="public JSON report of the first run (v1)")
    parser.add_argument("second", type=Path, help="public JSON report of the second run (v2)")
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args(argv)
    out = write_comparison(args.first, args.second, args.reports_dir)
    print(f"comparison: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
