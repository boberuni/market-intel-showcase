"""Typed settings, loaded from ``config/settings.toml`` plus environment variables.

How it works
------------
* Non-secret tuning values live in the committed TOML file, so every threshold is visible
  and reviewable in git.
* Secrets (API keys) only ever come from environment variables, optionally loaded from a
  gitignored ``.env`` file. :class:`Settings` keeps the key out of its ``repr`` so it can't leak
  into logs or tracebacks by accident.
* Everything is parsed into frozen dataclasses up front, so a typo in the TOML fails at start-up
  with a clear message instead of halfway through a collection run.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from marketintel.analysis.params import MethodParams

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "settings.toml"

PRIORITY_NAMES = ("history", "lists", "stats", "changes", "search")


class ConfigError(ValueError):
    """The settings file or environment is invalid."""


@dataclass(frozen=True)
class ProviderSettings:
    name: str
    base_url: str
    daily_limit: int
    ceiling: int
    per_minute: int
    history_window_days: int
    # Optional: only a provider that needs one sets it in its [providers.<name>] table.
    schedule_minutes: dict[str, int] | None = None  # its own job schedule (else [schedule])


@dataclass(frozen=True)
class Permission:
    """What a provider has allowed in writing. Live collection needs both core uses."""

    store_long_term: bool = False
    derived_analytics: bool = False
    answer_reference: str = ""
    # Separate from the two above: may excerpts of this provider's data be given to an AI
    # assistant? Needed only for `mi pack export` on live data.
    ai_processing: bool = False

    @property
    def granted(self) -> bool:
        return self.store_long_term and self.derived_analytics and bool(self.answer_reference)


@dataclass(frozen=True)
class Settings:
    user_agent: str
    live_collection_enabled: bool
    data_dir: Path
    backup_dir: Path
    backup_keep: int
    providers: dict[str, ProviderSettings]
    permissions: dict[str, Permission]
    priority_fractions: dict[str, float]
    hot_max: int
    warm_max: int
    dormant_after_days: int
    overlap_days: int
    history_refresh_minutes: int
    schedule_minutes: dict[str, int]
    search_keywords: tuple[str, ...]
    rising_min_players: int
    rising_limit: int
    top_pages: int
    top_page_size: int
    charts_limit: int
    lease_ttl_seconds: int
    # Thresholds and weights of the trend method (hypotheses; see analysis/params.py).
    method: MethodParams = field(default_factory=MethodParams)
    # Which source the live database is read with (scores, API, dashboard).
    live_source: str = "ccucheck"
    # repr=False: the key never appears when settings are printed or logged.
    ccucheck_api_key: str | None = field(default=None, repr=False)

    def provider(self, name: str) -> ProviderSettings:
        try:
            return self.providers[name]
        except KeyError as exc:
            raise ConfigError(
                f"unknown provider {name!r}; known: {sorted(self.providers)}"
            ) from exc

    def schedule_for(self, source: str) -> dict[str, int]:
        """Minutes between runs of each job for a source: its own table, else the shared one.

        A job that is missing from the table never becomes due for that source.
        """
        provider = self.providers.get(source)
        if provider is not None and provider.schedule_minutes is not None:
            return provider.schedule_minutes
        return self.schedule_minutes

    def source_for(self, mode: str) -> str:
        """The source a database of this mode is read with."""
        return "synthetic" if mode == "demo" else self.live_source

    def db_path(self, mode: str) -> Path:
        """Live and synthetic data live in different files, so they can never mix."""
        return self.data_dir / ("market.db" if mode == "live" else "demo.db")


def _require(table: dict[str, Any], key: str, kind: type, where: str) -> Any:
    if key not in table:
        raise ConfigError(f"missing setting {where}.{key}")
    value = table[key]
    # bool is a subclass of int in Python; don't let `true` pass as a number or vice versa.
    if kind is int and (isinstance(value, bool) or not isinstance(value, int)):
        raise ConfigError(f"{where}.{key} must be an integer, got {value!r}")
    if kind is not int and not isinstance(value, kind):
        raise ConfigError(f"{where}.{key} must be {kind.__name__}, got {value!r}")
    return value


def _default_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "MarketIntel"


def load_settings(config_path: Path | None = None, *, load_env_file: bool = True) -> Settings:
    """Read the TOML file and environment into a validated :class:`Settings`."""
    if load_env_file:
        load_dotenv(PROJECT_ROOT / ".env", override=False)
    path = config_path or Path(os.environ.get("MI_CONFIG", DEFAULT_CONFIG))
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"settings file not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"settings file {path} is not valid TOML: {exc}") from exc

    app = raw.get("app", {})
    paths = raw.get("paths", {})

    data_dir_setting = os.environ.get("MI_DATA_DIR") or paths.get("data_dir", "")
    data_dir = Path(data_dir_setting) if data_dir_setting else _default_data_dir()
    backup_dir = Path(os.environ.get("MI_BACKUP_DIR") or paths.get("backup_dir", "backups"))
    if not backup_dir.is_absolute():
        backup_dir = PROJECT_ROOT / backup_dir

    providers: dict[str, ProviderSettings] = {}
    for name, table in raw.get("providers", {}).items():
        where = f"providers.{name}"
        p = ProviderSettings(
            name=name,
            base_url=_require(table, "base_url", str, where).rstrip("/"),
            daily_limit=_require(table, "daily_limit", int, where),
            ceiling=_require(table, "ceiling", int, where),
            per_minute=_require(table, "per_minute", int, where),
            history_window_days=_require(table, "history_window_days", int, where),
            schedule_minutes=(
                {str(k): int(v) for k, v in table["schedule"].items()}
                if isinstance(table.get("schedule"), dict)
                else None
            ),
        )
        if not 0 < p.ceiling <= p.daily_limit:
            raise ConfigError(f"{where}.ceiling must be between 1 and daily_limit")
        providers[name] = p

    permissions = {
        name: Permission(
            store_long_term=bool(t.get("store_long_term", False)),
            derived_analytics=bool(t.get("derived_analytics", False)),
            answer_reference=str(t.get("answer_reference", "")),
            ai_processing=bool(t.get("ai_processing", False)),
        )
        for name, t in raw.get("permissions", {}).items()
    }

    live_enabled = bool(app.get("live_collection_enabled", False))
    # A kill-switch from the environment. It can only turn live collection OFF, never on, so
    # the tests (and anyone who wants everything stopped at once) need not edit the file.
    if os.environ.get("MI_LIVE_COLLECTION", "").strip().lower() in ("0", "false", "off", "no"):
        live_enabled = False
    live_source = str(app.get("live_source", "ccucheck"))
    # Checked only when the file names one: a minimal settings file has no providers at all.
    if live_source == "synthetic" or ("live_source" in app and live_source not in providers):
        raise ConfigError(
            f"app.live_source must be a real provider from [providers], got {live_source!r}"
        )

    fractions_raw = raw.get("budget", {}).get("priority_fractions", {})
    fractions: dict[str, float] = {}
    for name in PRIORITY_NAMES:
        value = float(fractions_raw.get(name, 1.0))
        if not 0.0 < value <= 1.0:
            raise ConfigError(f"budget.priority_fractions.{name} must be in (0, 1]")
        fractions[name] = value

    tiers = raw.get("tiers", {})
    schedule = {str(k): int(v) for k, v in raw.get("schedule", {}).items()}
    rising = raw.get("rising", {})
    top = raw.get("top", {})

    try:
        method = MethodParams.from_mapping(raw.get("method", {}))
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc

    return Settings(
        user_agent=str(app.get("user_agent", "market-intel/0.1")),
        live_collection_enabled=live_enabled,
        data_dir=data_dir,
        backup_dir=backup_dir,
        backup_keep=int(paths.get("backup_keep", 14)),
        providers=providers,
        permissions=permissions,
        priority_fractions=fractions,
        hot_max=int(tiers.get("hot_max", 120)),
        warm_max=int(tiers.get("warm_max", 400)),
        dormant_after_days=int(tiers.get("dormant_after_days", 14)),
        overlap_days=int(raw.get("history", {}).get("overlap_days", 1)),
        history_refresh_minutes=int(raw.get("history", {}).get("refresh_minutes", 1440)),
        schedule_minutes=schedule,
        search_keywords=tuple(str(k) for k in raw.get("search", {}).get("keywords", [])),
        rising_min_players=int(rising.get("min_players", 100)),
        rising_limit=int(rising.get("limit", 100)),
        top_pages=int(top.get("pages", 10)),
        top_page_size=int(top.get("page_size", 100)),
        charts_limit=int(raw.get("charts", {}).get("limit", 100)),
        lease_ttl_seconds=int(raw.get("lease", {}).get("ttl_seconds", 900)),
        method=method,
        live_source=live_source,
        ccucheck_api_key=os.environ.get("MI_CCUCHECK_API_KEY") or None,
    )
