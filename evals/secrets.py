"""Where the evaluation finds the data folder and the API key, without leaking either.

How it works
------------
* The key is read from ``.env`` with ``dotenv_values``, which returns the file's values as a
  dictionary **without** putting them into ``os.environ``. The key is handed straight to the
  API client and nowhere else: not to the environment (Claude Code itself would pick it up and
  bill the Console), not to the MCP server's process, not to a log or report.
* The data folder comes from ``load_settings().data_dir`` like everywhere else in the project,
  with ``MI_DATA_DIR`` taken from ``.env`` (the owner's PC sets it there).
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values

from marketintel.config import PROJECT_ROOT, load_settings

ENV_FILE = PROJECT_ROOT / ".env"


def data_dir() -> Path:
    values = dotenv_values(ENV_FILE) if ENV_FILE.is_file() else {}
    folder = os.environ.get("MI_DATA_DIR") or values.get("MI_DATA_DIR")
    if folder:
        os.environ["MI_DATA_DIR"] = folder  # a folder path, not a secret
    return load_settings(load_env_file=False).data_dir


def anthropic_key() -> str:
    values = dotenv_values(ENV_FILE) if ENV_FILE.is_file() else {}
    key = values.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit(f"ANTHROPIC_API_KEY is not set in {ENV_FILE}")
    return key
