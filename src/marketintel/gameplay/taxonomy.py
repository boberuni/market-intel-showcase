"""The mechanic taxonomy: loading ``config/taxonomy.toml`` and matching names against it.

How it works
------------
* The taxonomy is a committed file, not database rows, so the vocabulary is reviewable in git
  and every change to it shows up as a diff. Each stored tag records the taxonomy ``version``
  it was made with.
* :meth:`Taxonomy.match_name` looks for a term's keywords as **whole words** in a game's name
  ("pet" matches "Pet Simulator" and "Pets!", but not "Competition"). A match is only a
  suggestion: names are weak evidence, so these become low-confidence hypotheses.
* :meth:`Taxonomy.match_category` maps the provider's own genre label onto a term. The label is
  observed; choosing which of our terms it means is our mapping.
* Loading validates the file up front (an unknown facet, a missing label, a misspelt setting),
  so that a typo fails at start-up with a clear message.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from marketintel.config import PROJECT_ROOT, ConfigError
from marketintel.sources.base import GENRE_SEPARATOR

DEFAULT_TAXONOMY = PROJECT_ROOT / "config" / "taxonomy.toml"
_KEY = re.compile(r"^[a-z][a-z0-9_]*$")
# Text in brackets inside a game's name: "[UPD]", "(2x WEEKEND)", "【NEW MAP】".
_BANNER = re.compile(r"\[([^\]]*)\]|\(([^)]*)\)|\{([^}]*)\}|【([^】]*)】")
# Words that mark a bracketed part as news about the game rather than a description of it.
NEWS_WORDS = frozenset(
    {
        "upd", "update", "updated", "new", "now", "soon", "release", "released", "beta", "alpha",
        "event", "limited", "sale", "free", "code", "codes", "day", "days", "week", "weekend",
        "season", "winter", "summer", "spring", "autumn", "xmas", "christmas", "advent",
        "halloween", "easter", "valentine", "valentines", "anniversary", "collab",
    }
)  # fmt: skip


def _is_news(text: str) -> bool:
    """A bracketed part is news if it has a digit ("2x", "DAY 4", "v1.3") or a news word."""
    return any(ch.isdigit() for ch in text) or not NEWS_WORDS.isdisjoint(
        re.findall(r"[a-z]+", text.lower())
    )


def strip_banners(name: str) -> str:
    """A game's name without the bracketed parts that are news.

    Many game names carry a bracketed part, and they come in two kinds:

    * **news**: "[UPD]", "[2x WEEKEND]", "[STAMP HUNT DAY 4]". It says what happened this week,
      not what the game is, so a keyword found only there is a false lead (a driving game is not
      a hunting game because its event banner says "hunt"). These are removed;
    * **a description**: "[HORROR]", "[Obby]". The developer is telling us the genre, so these
      are kept (only the brackets go).

    If nothing is left after removing the news, the name is kept whole.
    """

    def replace(match: re.Match[str]) -> str:
        inner = next((group for group in match.groups() if group is not None), "")
        return " " if _is_news(inner) else f" {inner} "

    core = " ".join(_BANNER.sub(replace, name).split())
    return core or name


@dataclass(frozen=True)
class Term:
    key: str
    facet: str
    label: str
    description: str
    keywords: tuple[str, ...] = ()
    vendor_categories: tuple[str, ...] = ()


@dataclass(frozen=True)
class Taxonomy:
    version: str
    facets: dict[str, str]  # facet key -> title, in file order
    terms: dict[str, Term]  # term key -> term, in file order

    def __contains__(self, key: object) -> bool:
        return key in self.terms

    def label(self, key: str) -> str:
        term = self.terms.get(key)
        return term.label if term else key

    @cached_property
    def _patterns(self) -> list[tuple[str, str, re.Pattern[str]]]:
        """(term, keyword, compiled whole-word pattern), longest keywords first."""
        out = []
        for term in self.terms.values():
            for keyword in term.keywords:
                words = r"\s+".join(re.escape(w) for w in keyword.split())
                # Letters or digits on either side mean we are inside a longer word: no match.
                # A plural "s" is allowed, so "pet" also finds "Pets".
                out.append((term.key, keyword, re.compile(rf"(?<![a-z0-9]){words}s?(?![a-z0-9])")))
        return sorted(out, key=lambda item: -len(item[1]))

    def match_name(self, name: str | None, *, keep_banners: bool = False) -> dict[str, str]:
        """Terms suggested by a game's name: ``{term: the keyword that matched}``.

        Bracketed news is ignored (see :func:`strip_banners`). ``keep_banners`` matches the
        whole name instead; only the audit uses it, to count what ignoring the news removes.
        """
        if not name:
            return {}
        text = (name if keep_banners else strip_banners(name)).lower()
        found: dict[str, str] = {}
        for term, keyword, pattern in self._patterns:
            if term not in found and pattern.search(text):
                found[term] = keyword
        return found

    @cached_property
    def _by_category(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for term in self.terms.values():
            for category in term.vendor_categories:
                out.setdefault(category.strip().lower(), []).append(term.key)
        return out

    def match_category(self, category: str | None) -> list[str]:
        """Terms the provider's genre label maps onto (usually none or one).

        A two-level label ("Simulation > Tycoon") matches through either level.
        """
        if not category:
            return []
        found: list[str] = []
        for part in (category, *category.split(GENRE_SEPARATOR)):
            for term in self._by_category.get(part.strip().lower(), []):
                if term not in found:
                    found.append(term)
        return found


def _strings(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"{where} must be a list of non-empty strings")
    return tuple(v.strip().lower() if "keywords" in where else v.strip() for v in value)


def load_taxonomy(path: Path | None = None) -> Taxonomy:
    """Read and validate the taxonomy file."""
    path = path or DEFAULT_TAXONOMY
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"taxonomy file not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"taxonomy file {path} is not valid TOML: {exc}") from exc

    version = raw.get("version")
    if not isinstance(version, str) or not version:
        raise ConfigError("taxonomy: `version` must be a non-empty string")
    facets_raw = raw.get("facets")
    if not isinstance(facets_raw, dict) or not facets_raw:
        raise ConfigError("taxonomy: `[facets]` must list at least one facet")
    facets = {str(k): str(v) for k, v in facets_raw.items()}

    terms: dict[str, Term] = {}
    for key, table in (raw.get("terms") or {}).items():
        where = f"taxonomy term {key!r}"
        if not _KEY.match(key):
            raise ConfigError(f"{where}: keys use lower-case letters, digits and underscores")
        if not isinstance(table, dict):
            raise ConfigError(f"{where} must be a table")
        unknown = set(table) - {"facet", "label", "description", "keywords", "vendor_categories"}
        if unknown:
            raise ConfigError(f"{where}: unknown setting(s) {sorted(unknown)}")
        facet = table.get("facet")
        if facet not in facets:
            raise ConfigError(f"{where}: facet {facet!r} is not listed under [facets]")
        label, description = table.get("label"), table.get("description")
        if not isinstance(label, str) or not label.strip():
            raise ConfigError(f"{where}: `label` is required")
        if not isinstance(description, str) or not description.strip():
            raise ConfigError(f"{where}: `description` is required")
        terms[key] = Term(
            key=key,
            facet=str(facet),
            label=label.strip(),
            description=description.strip(),
            keywords=_strings(table.get("keywords", []), f"{where}: keywords"),
            vendor_categories=_strings(
                table.get("vendor_categories", []), f"{where}: vendor_categories"
            ),
        )
    if not terms:
        raise ConfigError("taxonomy: no terms defined")
    return Taxonomy(version=version, facets=facets, terms=terms)
