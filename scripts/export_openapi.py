"""Write the API's contract (its OpenAPI document) to ``web/openapi.json``.

The dashboard's TypeScript types are generated from that file (``npm run gen:api`` in ``web/``),
and a test fails if the file no longer matches the API. So after changing ``api/schemas.py`` or
a route:

    py -m uv run python scripts/export_openapi.py
    cd web; npm run gen:api
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from marketintel.api.app import create_app
from marketintel.config import PROJECT_ROOT, load_settings

TARGET = PROJECT_ROOT / "web" / "openapi.json"


def current_spec() -> dict[str, Any]:
    """The contract as the code defines it right now (no database is needed for this)."""
    settings = load_settings(load_env_file=False)
    return create_app(settings, "demo", static_dir=None).openapi()


def render(spec: dict[str, Any]) -> str:
    return json.dumps(spec, indent=2, sort_keys=True) + "\n"


def main(target: Path = TARGET) -> None:
    target.write_bytes(render(current_spec()).encode("utf-8"))
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
