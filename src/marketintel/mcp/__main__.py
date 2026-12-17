"""Start the read-only MCP server over stdio.

Usage (an MCP client starts this; it is not meant to be typed by hand)::

    python -m marketintel.mcp --db C:\\path\\to\\market.db [--descriptions v1|v2]

The database path is required on purpose: the server never guesses which file to read, so it
can point at a frozen evaluation snapshot as easily as at the live database.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from marketintel.mcp.descriptions import DESCRIPTIONS
from marketintel.mcp.server import build_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m marketintel.mcp", description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="SQLite file to read (read-only)")
    parser.add_argument("--descriptions", choices=sorted(DESCRIPTIONS), default="v2")
    args = parser.parse_args(argv)
    if not args.db.is_file():
        parser.error(f"database not found: {args.db}")
    build_server(args.db, args.descriptions).run("stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
