"""Tags: which taxonomy terms apply to which game, and on what evidence.

How it works
------------
A term can reach a game four ways, each stored as its own row in ``game_tags``:

=============  ===========  ==========  ============================================
origin         evidence     confidence  where it comes from
=============  ===========  ==========  ============================================
``vendor``     observed     medium      the provider's own genre label
``keyword``    hypothesis   low         a word in the game's name
``play_note``  opinion      high        the owner tagged it after playing
``ai``         opinion      (as given)  a suggestion from an AI evidence pack
=============  ===========  ==========  ============================================

On top of the suggestions sits the owner's **decision** (``tag_decisions``), and it always wins:

* *accepted*: the term applies, even with no suggestion behind it (a hand-added tag);
* *rejected*: the term does not apply, and no later suggestion brings it back;
* no decision: the term applies if a non-AI source suggests it. **An AI suggestion alone never
  applies**: it stays "proposed" until the owner accepts it.

:func:`auto_tag` rebuilds the ``vendor`` and ``keyword`` rows from the current names and the
current taxonomy. It is idempotent, and it never touches decisions, play-note tags or AI rows.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Literal

from marketintel.db.connection import transaction
from marketintel.gameplay.taxonomy import Taxonomy

Origin = Literal["vendor", "keyword", "play_note", "ai"]
Decision = Literal["accepted", "rejected"]

# When a term has several sources, the first of these is shown as "the" reason.
ORIGIN_ORDER: tuple[Origin, ...] = ("vendor", "play_note", "keyword", "ai")
_EVIDENCE = {"vendor": "observed", "keyword": "hypothesis", "play_note": "opinion", "ai": "opinion"}


@dataclass(frozen=True)
class AutoTagStats:
    games: int
    added: int
    updated: int
    removed: int
    total: int


def auto_tag(conn: sqlite3.Connection, taxonomy: Taxonomy, source: str, now: int) -> AutoTagStats:
    """Bring the ``vendor`` and ``keyword`` suggestions up to date for every game of ``source``."""
    games = conn.execute(
        "SELECT g.game_id,"
        " (SELECT m.name FROM game_metadata m WHERE m.game_id = g.game_id AND m.source = ?"
        "   AND m.name IS NOT NULL ORDER BY m.ingested_at DESC LIMIT 1),"
        " (SELECT m.category FROM game_metadata m WHERE m.game_id = g.game_id AND m.source = ?"
        "   AND m.category IS NOT NULL ORDER BY m.ingested_at DESC LIMIT 1)"
        " FROM games g JOIN game_sources s ON s.game_id = g.game_id AND s.source = ?",
        (source, source, source),
    ).fetchall()

    wanted: dict[tuple[int, str, str], str] = {}
    for game_id, name, category in games:
        for term in taxonomy.match_category(category):
            wanted[(int(game_id), term, "vendor")] = f"the provider's genre is {category!r}"
        for term, keyword in taxonomy.match_name(name).items():
            wanted[(int(game_id), term, "keyword")] = f"the name contains {keyword!r}"

    game_ids = {int(g[0]) for g in games}
    existing = {
        (int(r[0]), str(r[1]), str(r[2])): (str(r[3]), str(r[4]))
        for r in conn.execute(
            "SELECT game_id, term, origin, reason, taxonomy_version FROM game_tags"
            " WHERE origin IN ('vendor', 'keyword')"
        )
        if int(r[0]) in game_ids
    }
    inserts = [k for k in wanted if k not in existing]
    updates = [
        k
        for k, reason in wanted.items()
        if k in existing and existing[k] != (reason, taxonomy.version)
    ]
    deletes = [k for k in existing if k not in wanted]
    with transaction(conn):
        conn.executemany(
            "INSERT INTO game_tags (game_id, term, origin, evidence, confidence, reason,"
            " taxonomy_version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    game_id,
                    term,
                    origin,
                    _EVIDENCE[origin],
                    "medium" if origin == "vendor" else "low",
                    wanted[(game_id, term, origin)],
                    taxonomy.version,
                    now,
                    now,
                )
                for game_id, term, origin in inserts
            ],
        )
        conn.executemany(
            "UPDATE game_tags SET reason = ?, taxonomy_version = ?, updated_at = ?"
            " WHERE game_id = ? AND term = ? AND origin = ?",
            [(wanted[k], taxonomy.version, now, *k) for k in updates],
        )
        conn.executemany(
            "DELETE FROM game_tags WHERE game_id = ? AND term = ? AND origin = ?", deletes
        )
    return AutoTagStats(len(games), len(inserts), len(updates), len(deletes), len(wanted))


def add_source(
    conn: sqlite3.Connection,
    taxonomy: Taxonomy,
    game_id: int,
    term: str,
    origin: Literal["play_note", "ai"],
    *,
    confidence: str,
    reason: str,
    now: int,
) -> None:
    """Record that a play note or an AI pack suggests ``term`` for a game."""
    if term not in taxonomy:
        raise ValueError(f"unknown taxonomy term {term!r}")
    if confidence not in ("low", "medium", "high"):
        raise ValueError(f"confidence must be low, medium or high, not {confidence!r}")
    conn.execute(
        "INSERT INTO game_tags (game_id, term, origin, evidence, confidence, reason,"
        " taxonomy_version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (game_id, term, origin) DO UPDATE SET confidence = excluded.confidence,"
        "  reason = excluded.reason, taxonomy_version = excluded.taxonomy_version,"
        "  updated_at = excluded.updated_at",
        (game_id, term, origin, _EVIDENCE[origin], confidence, reason, taxonomy.version, now, now),
    )


def decide(
    conn: sqlite3.Connection,
    taxonomy: Taxonomy,
    game_id: int,
    term: str,
    decision: Decision | None,
    now: int,
) -> None:
    """Record the owner's verdict on a (game, term). ``None`` withdraws it."""
    if term not in taxonomy:
        raise ValueError(f"unknown taxonomy term {term!r}")
    if decision is None:
        conn.execute("DELETE FROM tag_decisions WHERE game_id = ? AND term = ?", (game_id, term))
        return
    if decision not in ("accepted", "rejected"):
        raise ValueError(f"decision must be accepted or rejected, not {decision!r}")
    conn.execute(
        "INSERT INTO tag_decisions (game_id, term, decision, decided_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (game_id, term) DO UPDATE SET decision = excluded.decision,"
        "  decided_at = excluded.decided_at",
        (game_id, term, decision, now),
    )


def effective_tags(
    conn: sqlite3.Connection, taxonomy: Taxonomy | None = None
) -> dict[int, set[str]]:
    """The terms that currently apply to each game (see the module docstring for the rule)."""
    tags: dict[int, set[str]] = {}
    for game_id, term in conn.execute(
        "SELECT DISTINCT game_id, term FROM game_tags WHERE origin != 'ai'"
    ):
        tags.setdefault(int(game_id), set()).add(str(term))
    for game_id, term, decision in conn.execute(
        "SELECT game_id, term, decision FROM tag_decisions"
    ):
        terms = tags.setdefault(int(game_id), set())
        if decision == "accepted":
            terms.add(str(term))
        else:
            terms.discard(str(term))
    if taxonomy is not None:
        tags = {g: {t for t in terms if t in taxonomy} for g, terms in tags.items()}
    return {g: terms for g, terms in tags.items() if terms}


def game_tags(conn: sqlite3.Connection, taxonomy: Taxonomy, game_id: int) -> list[dict[str, Any]]:
    """Every term suggested or decided for one game, with its status and its sources."""
    sources: dict[str, list[dict[str, Any]]] = {}
    for r in conn.execute(
        "SELECT term, origin, evidence, confidence, reason FROM game_tags WHERE game_id = ?",
        (game_id,),
    ):
        sources.setdefault(str(r["term"]), []).append(
            {k: r[k] for k in ("origin", "evidence", "confidence", "reason")}
        )
    decisions = {
        str(r[0]): str(r[1])
        for r in conn.execute(
            "SELECT term, decision FROM tag_decisions WHERE game_id = ?", (game_id,)
        )
    }
    out = []
    for key, term in taxonomy.terms.items():  # taxonomy order; terms no longer defined are skipped
        rows = sorted(sources.get(key, []), key=lambda s: ORIGIN_ORDER.index(s["origin"]))
        decision = decisions.get(key)
        if not rows and decision is None:
            continue
        if decision == "rejected":
            status = "rejected"
        elif decision == "accepted" or any(s["origin"] != "ai" for s in rows):
            status = "applied"
        else:
            status = "proposed"
        out.append(
            {
                "term": key,
                "label": term.label,
                "facet": term.facet,
                "facet_title": taxonomy.facets[term.facet],
                "status": status,
                "decision": decision,
                # A hand-added tag has no source rows: it is the owner's own judgment.
                "evidence": rows[0]["evidence"] if rows else "opinion",
                "sources": rows,
            }
        )
    return out


def proposals(conn: sqlite3.Connection, taxonomy: Taxonomy) -> list[dict[str, Any]]:
    """AI suggestions still waiting for the owner: no decision yet, and no other source."""
    rows = conn.execute(
        "SELECT t.game_id, t.term, t.confidence, t.reason, t.updated_at FROM game_tags t"
        " WHERE t.origin = 'ai'"
        " AND NOT EXISTS (SELECT 1 FROM tag_decisions d WHERE d.game_id = t.game_id AND d.term = t.term)"
        " AND NOT EXISTS (SELECT 1 FROM game_tags o WHERE o.game_id = t.game_id AND o.term = t.term"
        "                  AND o.origin != 'ai')"
        " ORDER BY t.updated_at DESC, t.game_id, t.term"
    ).fetchall()
    return [
        {
            "game_id": int(r["game_id"]),
            "term": str(r["term"]),
            "label": taxonomy.label(str(r["term"])),
            "confidence": r["confidence"],
            "reason": r["reason"],
            "suggested_at": r["updated_at"],
        }
        for r in rows
        if str(r["term"]) in taxonomy
    ]


def keyword_audit(
    conn: sqlite3.Connection, taxonomy: Taxonomy, source: str, *, samples: int = 0
) -> list[dict[str, Any]]:
    """How each name keyword behaves on the stored names, for reviewing the vocabulary.

    One row per (term, keyword) that matched at least one game, most matches first:

    * ``games``: games whose name (without banners) contains the keyword;
    * ``in_banner_only``: games where the keyword appears only inside a bracketed banner, so
      it is no longer counted;
    * ``with_genre`` and ``genre_agrees``: of the matched games that have a provider genre, how
      many have a genre that maps onto the *same* term. Only for terms that have a genre
      mapping at all (``None`` otherwise). A keyword whose games' genres rarely agree is
      probably matching the wrong thing;
    * ``top_genres``: the most common genres among the matched games;
    * ``samples``: up to ``samples`` matched names, for the owner to read. Empty by default.

    Read-only. The counts are a prompt to look, not a measured error rate: nobody has checked
    which matches are right.
    """
    games = conn.execute(
        "SELECT g.game_id,"
        " (SELECT m.name FROM game_metadata m WHERE m.game_id = g.game_id AND m.source = ?"
        "   AND m.name IS NOT NULL ORDER BY m.ingested_at DESC LIMIT 1),"
        " (SELECT m.category FROM game_metadata m WHERE m.game_id = g.game_id AND m.source = ?"
        "   AND m.category IS NOT NULL ORDER BY m.ingested_at DESC LIMIT 1)"
        " FROM games g JOIN game_sources s ON s.game_id = g.game_id AND s.source = ?",
        (source, source, source),
    ).fetchall()
    mapped_terms = {t.key for t in taxonomy.terms.values() if t.vendor_categories}
    rows: dict[tuple[str, str], dict[str, Any]] = {}

    def row(term: str, keyword: str) -> dict[str, Any]:
        return rows.setdefault(
            (term, keyword),
            {
                "term": term,
                "label": taxonomy.label(term),
                "keyword": keyword,
                "games": 0,
                "in_banner_only": 0,
                "with_genre": 0,
                "genre_agrees": 0 if term in mapped_terms else None,
                "_genres": {},
                "_names": [],
            },
        )

    for _game_id, name, category in games:
        kept = taxonomy.match_name(name)
        for term, keyword in taxonomy.match_name(name, keep_banners=True).items():
            if term not in kept:
                row(term, keyword)["in_banner_only"] += 1
        genre_terms = taxonomy.match_category(category)
        for term, keyword in kept.items():
            r = row(term, keyword)
            r["games"] += 1
            r["_names"].append(str(name))
            if category:
                r["with_genre"] += 1
                r["_genres"][category] = r["_genres"].get(category, 0) + 1
                if r["genre_agrees"] is not None and term in genre_terms:
                    r["genre_agrees"] += 1
    out = []
    for r in rows.values():
        genres = sorted(r.pop("_genres").items(), key=lambda kv: (-kv[1], kv[0]))
        names = sorted(r.pop("_names"))
        r["top_genres"] = [{"genre": g, "games": n} for g, n in genres[:3]]
        r["samples"] = names[:samples] if samples > 0 else []
        out.append(r)
    return sorted(out, key=lambda r: (-r["games"], -r["in_banner_only"], r["term"], r["keyword"]))
