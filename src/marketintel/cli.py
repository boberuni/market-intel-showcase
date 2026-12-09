"""The ``mi`` command line (Phase 1's only interface; the dashboard arrives in Phase 2).

Commands::

    mi demo seed [--seed 42] [--games 600] [--days 14] [--force]   build demo.db by simulation
    mi collect [--source synthetic|ccucheck] [--job NAME ...] [--dry-run]
    mi health [--db demo|live] [--strict]
    mi backup create|verify|restore [--db demo|live] ...
    mi watch add|remove|list ID [--db demo|live]
    mi game ID [--as-of 2026-12-01T00:00:00Z] [--resolution hour|day] [--db demo|live]
    mi analyze [--db demo|live] [--top 5]      compute trend scores and category lists
    mi validate [--evaluations 4] [--step-days 3]   check the method on demo data (known answers)
    mi serve [--db demo|live] [--port 8000]    local API + dashboard at http://127.0.0.1:8000
    mi tag auto|list|add|reject|clear|terms|audit [ID] [TERM]   gameplay tags (Phase 3)
    mi tags                                    demand per tag, from the latest scoring run
    mi note add|list ID [--text ...] [--minutes N] [--rating 1-5] [--tag TERM ...]
    mi journal add|check|list|lesson ...       predictions, checked when they fall due
    mi pack export|import ...                  evidence packs for AI tag suggestions
    mi idea add|list|show|edit|ref|unref|decide|save|export|delete ...   idea validation (Phase 4)
    mi count list|distrust|trust|clear ...     player counts that look unusual; your own mark
    mi init --db live          create the (empty) live database ahead of time

Exit codes: 0 = fine, 1 = problems found or a command failed, 2 = refused (e.g. live
collection not permitted yet).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from marketintel import __version__
from marketintel.analysis import unusual
from marketintel.analysis.engine import (
    AnalysisResult,
    analysis_due,
    data_now,
    latest_run,
    run_analysis,
    summarise,
)
from marketintel.analysis.validate import format_validation, validate_demo
from marketintel.api.queries import ATTRIBUTION, limitations
from marketintel.backup import (
    create_backup,
    latest_backup,
    record_verification,
    restore_backup,
    verify_backup,
)
from marketintel.collect.jobs import estimate_requests
from marketintel.collect.runner import JOB_NAMES, due_jobs, run_collection
from marketintel.config import PROJECT_ROOT, ConfigError, Settings, load_settings
from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.db.mode import ModeError, open_database
from marketintel.demo.seed import seed_demo
from marketintel.gameplay import ideas, journal, notes, packs, tagging, trust
from marketintel.gameplay.taxonomy import load_taxonomy
from marketintel.health import build_report, format_report
from marketintel.timeutil import DAY, SystemClock, parse_iso, to_iso
from marketintel.wiring import LiveCollectionRefusedError, build_collector, mode_for_source


def _open(settings: Settings, db: str) -> sqlite3.Connection:
    path = settings.db_path(db)
    if not path.exists():
        hint = "mi demo seed" if db == "demo" else "mi init --db live"
        raise SystemExit(f"{path} does not exist yet (run `{hint}`)")
    return open_database(path, "demo" if db == "demo" else "live", SystemClock().now())


def cmd_init(args: argparse.Namespace, settings: Settings) -> int:
    conn = open_database(settings.db_path(args.db), args.db, SystemClock().now())
    conn.close()
    print(f"{args.db} database ready at {settings.db_path(args.db)}")
    return 0


def cmd_demo_seed(args: argparse.Namespace, settings: Settings) -> int:
    print(
        f"Simulating {args.days} day(s) of collection over {args.games} synthetic games "
        f"(seed {args.seed})..."
    )
    summary = seed_demo(
        settings,
        seed=args.seed,
        n_games=args.games,
        days=args.days,
        force=args.force,
        progress=print if args.verbose else None,
    )
    print(f"Demo database: {summary.path}")
    print(
        f"  collector runs: {summary.runs}, requests: {summary.requests}, "
        f"busiest simulated day: {summary.max_requests_per_day} requests"
    )
    conn = _open(settings, "demo")
    try:
        result = _score(conn, settings, "synthetic", _data_now(conn, "synthetic"))
        print(summarise(result, _names(conn), top=0))
    finally:
        conn.close()
    print("Next: `mi analyze`, `mi validate`, `mi health` or `mi game <place_id>`")
    return 0


def cmd_collect(args: argparse.Namespace, settings: Settings) -> int:
    clock = SystemClock()
    try:
        collector = build_collector(settings, clock, args.source)
    except LiveCollectionRefusedError as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        if args.dry_run:
            names = args.job or due_jobs(collector.conn, args.source, settings, clock.now())
            total = 0
            print(f"Dry run for {args.source} (nothing sent). Due jobs and upper-bound requests:")
            for n in names:
                est = estimate_requests(n, collector.conn, settings)
                total += est
                print(f"  {n:<13} <= {est}")
            usage = collector.budget.usage()
            print(f"Total <= {total}; budget today {usage.effective_used}/{usage.ceiling}")
            return 0
        report = run_collection(
            collector.conn,
            collector.ctx,
            collector.budget,
            only=args.job,
            requests_counter=lambda: collector.client.requests_sent,
        )
        if report.status == "skipped":
            print(f"Skipped: {report.message}")
            return 0
        if report.status == "nothing-due":
            print("Nothing due.")
            return 0
        for o in report.outcomes:
            detail = o.error or (o.stats.stopped_early if o.stats else None) or ""
            stored = o.stats.stored if o.stats else 0
            print(
                f"  {o.job:<13} {o.status:<8} requests={o.requests:<4} stored={stored:<6} {detail}"
            )
        if report.status == "stopped":
            print(f"Stopped: {report.message}", file=sys.stderr)
        _analyze_if_due(collector.conn, settings, args.source, clock.now())
        return (
            1
            if report.status == "stopped" or any(o.status == "failed" for o in report.outcomes)
            else 0
        )
    finally:
        collector.close()
        collector.conn.close()


def _names(conn: sqlite3.Connection) -> dict[int, str]:
    """Latest known name of every game."""
    return {
        int(r[0]): str(r[1])
        for r in conn.execute(
            "SELECT game_id, name FROM game_metadata WHERE name IS NOT NULL ORDER BY ingested_at"
        )
    }


def _data_now(conn: sqlite3.Connection, source: str) -> int:
    return data_now(conn, source, SystemClock().now())


def _score(conn: sqlite3.Connection, settings: Settings, source: str, now: int) -> AnalysisResult:
    """Everything that is recomputed when new data has arrived, in order.

    1. Tag suggestions from names and genres (a renamed game may match different words).
    2. Journal predictions whose outcome days are now complete.
    3. The scoring run, which also stores demand per tag.
    """
    tagging.auto_tag(conn, load_taxonomy(), source, now)
    with transaction(conn):
        journal.check_due(conn, settings.method, source, now)
    return run_analysis(conn, settings.method, source, now)


def _analyze_if_due(conn: sqlite3.Connection, settings: Settings, source: str, now: int) -> None:
    """Recompute scores after collecting, if the last score run is old enough.

    Scoring is a convenience on top of collection, so a failure here is reported but never
    turns a successful collection into a failed one.
    """
    try:
        if analysis_due(conn, source, now, settings.method):
            result = _score(conn, settings, source, now)
            print(f"  scores: {result.games_scored} games scored (run {result.score_run_id})")
    except sqlite3.Error as exc:
        print(f"  scores: not updated ({exc})", file=sys.stderr)


def cmd_analyze(args: argparse.Namespace, settings: Settings) -> int:
    conn = _open(settings, args.db)
    source = settings.source_for(args.db)
    try:
        result = _score(conn, settings, source, _data_now(conn, source))
        print(summarise(result, _names(conn), top=args.top))
        return 0
    finally:
        conn.close()


def cmd_validate(args: argparse.Namespace, settings: Settings) -> int:
    conn = _open(settings, "demo")
    try:
        report = validate_demo(
            conn,
            settings.method,
            now=_data_now(conn, "synthetic"),
            evaluations=args.evaluations,
            step_days=args.step_days,
        )
    finally:
        conn.close()
    print(format_validation(report))
    return 0


def _game_or_none(conn: sqlite3.Connection, any_id: int) -> int | None:
    game_id = repo.find_game(conn, any_id)
    if game_id is None:
        print(f"No tracked game with id {any_id}.")
    return game_id


def cmd_tag(args: argparse.Namespace, settings: Settings) -> int:
    taxonomy = load_taxonomy()
    if args.action == "terms":
        for facet, title in taxonomy.facets.items():
            print(title)
            for term in taxonomy.terms.values():
                if term.facet == facet:
                    print(f"  {term.key:<22} {term.label}: {term.description}")
        return 0
    conn = _open(settings, args.db)
    source = settings.source_for(args.db)
    try:
        if args.action == "auto":
            stats = tagging.auto_tag(conn, taxonomy, source, _data_now(conn, source))
            print(
                f"{stats.total} suggestions over {stats.games} games "
                f"(+{stats.added} new, {stats.updated} changed, -{stats.removed} removed)"
            )
            return 0
        if args.action == "audit":
            rows = tagging.keyword_audit(conn, taxonomy, source, samples=args.samples)
            print(
                "Name keywords on the stored names (a prompt to look, not an error rate).\n"
                "  'agrees' = of the matched games with a genre, how many have a genre that maps\n"
                "  to the same tag. 'banner' = matches ignored because they were inside [brackets].\n"
                f"  {'tag':<20}{'keyword':<15}{'games':>6}{'agrees':>9}{'banner':>8}  most common genres"
            )
            for r in rows:
                agrees = (
                    "-" if r["genre_agrees"] is None else f"{r['genre_agrees']}/{r['with_genre']}"
                )
                genres = ", ".join(f"{g['genre']} ({g['games']})" for g in r["top_genres"])
                print(
                    f"  {r['label'][:19]:<20}{r['keyword'][:14]:<15}{r['games']:>6}{agrees:>9}"
                    f"{r['in_banner_only']:>8}  {genres}"
                )
                for name in r["samples"]:
                    print(f"      {name}")
            return 0
        game_id = _game_or_none(conn, args.id)
        if game_id is None:
            return 1
        if args.action == "list":
            for t in tagging.game_tags(conn, taxonomy, game_id):
                why = (
                    "; ".join(f"{s['origin']}: {s['reason']}" for s in t["sources"])
                    or "added by hand"
                )
                print(f"  {t['status']:<9} {t['term']:<22} {t['label']}  ({why})")
            return 0
        if not args.term:
            raise SystemExit(f"usage: mi tag {args.action} ID TERM")
        decision = {"add": "accepted", "reject": "rejected", "clear": None}[args.action]
        try:
            with transaction(conn):
                tagging.decide(conn, taxonomy, game_id, args.term, decision, SystemClock().now())  # type: ignore[arg-type]
        except ValueError as exc:
            print(f"{exc} (see `mi tag terms`)")
            return 1
        print(f"{args.action}: {args.term} on game {game_id}")
        return 0
    finally:
        conn.close()


def cmd_tags(args: argparse.Namespace, settings: Settings) -> int:
    taxonomy = load_taxonomy()
    conn = _open(settings, args.db)
    try:
        run = latest_run(conn, settings.source_for(args.db))
        if run is None:
            print("No scores yet. Run `mi analyze`.")
            return 1
        rows = conn.execute(
            "SELECT * FROM tag_demand WHERE score_run_id = ? ORDER BY players DESC",
            (run["score_run_id"],),
        ).fetchall()
        print(
            "Demand per tag (a hypothesis: most tags come from words in names).\n"
            "'trusted' leaves out the games set aside for an unusual player count (`mi count list`).\n"
            f"  {'tag':<24}{'games':>6}{'players':>11}{'trusted':>11}{'aside':>6}{'growth':>8}"
            f"{'growing':>9}{'top 3':>7}{'new':>5}"
        )

        def pct(value: float | None) -> str:
            return "-" if value is None else f"{value * 100:.0f}%"

        for r in rows:
            if r["term"] not in taxonomy:
                continue
            growth = "-" if r["growth"] is None else f"{r['growth']:+.2f}"
            players = "-" if r["players"] is None else f"{r['players']:,.0f}"
            trusted = "-" if r["players_trusted"] is None else f"{r['players_trusted']:,.0f}"
            print(
                f"  {taxonomy.label(r['term']):<24}{r['games']:>6}{players:>11}{trusted:>11}"
                f"{r['set_aside_games']:>6}{growth:>8}"
                f"{pct(r['growing_share']):>9}{pct(r['top3_share']):>7}{r['new_entrants']:>5}"
            )
        return 0
    finally:
        conn.close()


def cmd_count(args: argparse.Namespace, settings: Settings) -> int:
    """Player counts that look unusual, and the owner's own word on them."""
    conn = _open(settings, args.db)
    source = settings.source_for(args.db)
    now = SystemClock().now()
    try:
        if args.action == "list":
            run = latest_run(conn, source)
            marks = trust.marks(conn)
            scored: dict[int, tuple[float | None, list[str], dict[str, Any]]] = {}
            if run is not None:
                for r in conn.execute(
                    "SELECT game_id, recent_mean, labels, components FROM game_scores"
                    " WHERE score_run_id = ?",
                    (run["score_run_id"],),
                ):
                    scored[int(r["game_id"])] = (
                        r["recent_mean"],
                        json.loads(r["labels"]),
                        json.loads(r["components"]),
                    )
            flagged = {g for g, (_, labels, _) in scored.items() if unusual.LABEL in labels}
            shown = sorted(
                flagged | set(marks),
                key=lambda g: -(scored.get(g, (None, [], {}))[0] or 0.0),
            )
            if not shown:
                print("No player count is flagged as unusual, and you have marked none.")
                if run is None:
                    print("(No scores yet. Run `mi analyze`.)")
                return 0
            print(
                "Player counts that look unusual, or that you marked. A flag is a guess: it\n"
                "cannot tell bots from real players who idle. Your mark wins over it."
            )
            for g in shown:
                size, _, c = scored.get(g, (None, [], {}))
                mark = marks.get(g)
                state = (
                    f"you {mark.mark} it"
                    if mark and g not in flagged
                    else f"flagged, you {mark.mark} it"
                    if mark
                    else "flagged"
                )
                aside = trust.is_set_aside(g in flagged, mark.mark if mark else None)
                players = "-" if size is None else f"{size:,.0f}"
                print(
                    f"  game {g:<7}{players:>11} players  {repo.game_ref(conn, g).name}"
                    f"  [{state}; {'set aside' if aside else 'counted'}]"
                )
                for line in unusual.reasons_from(c):
                    print(f"      - {line}")
                if mark and mark.note:
                    print(f"      your note: {mark.note}")
            return 0
        game_id = repo.find_game(conn, args.id)
        if game_id is None:
            print(f"No tracked game with id {args.id}.")
            return 1
        name = repo.game_ref(conn, game_id).name
        with transaction(conn):
            if args.action == "clear":
                had = trust.clear_mark(conn, game_id)
                print(f"{'Mark removed from' if had else 'There was no mark on'} {name}.")
                return 0
            trust.set_mark(conn, game_id, args.action, now=now, note=args.note or "")
        effect = (
            "its players are left out of the trusted tag totals"
            if args.action == "distrust"
            else "its players stay in the trusted tag totals, even if the method flags it"
        )
        print(f"You {args.action} the player count of {name}: {effect}.")
        print("Totals follow at the next scoring run (`mi analyze`).")
        return 0
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()


def cmd_note(args: argparse.Namespace, settings: Settings) -> int:
    conn = _open(settings, args.db)
    try:
        game_id = _game_or_none(conn, args.id)
        if game_id is None:
            return 1
        if args.action == "list":
            for s in notes.list_sessions(conn, game_id):
                rating = f"{s['rating']}/5" if s["rating"] else "unrated"
                print(f"  #{s['session_id']} {to_iso(s['played_at'])[:10]}  {rating}  {s['notes']}")
            return 0
        if not args.text:
            raise SystemExit(
                'usage: mi note add ID --text "what you found" [--minutes N] [--rating 1-5]'
            )
        try:
            with transaction(conn):
                session_id = notes.add_session(
                    conn,
                    load_taxonomy(),
                    game_id,
                    notes=args.text,
                    now=SystemClock().now(),
                    minutes=args.minutes,
                    rating=args.rating,
                    tags=args.tag or [],
                )
        except ValueError as exc:
            print(exc)
            return 1
        print(f"note #{session_id} saved for game {game_id}")
        return 0
    finally:
        conn.close()


def cmd_journal(args: argparse.Namespace, settings: Settings) -> int:
    conn = _open(settings, args.db)
    source = settings.source_for(args.db)
    # Predictions are stamped with the real clock: they cannot be backdated.
    now = SystemClock().now()
    try:
        if args.action == "add":
            game_id = _game_or_none(conn, args.id or 0)
            if game_id is None:
                return 1
            try:
                with transaction(conn):
                    pid = journal.create(
                        conn,
                        settings.method,
                        source,
                        game_id,
                        expect=args.expect or "",
                        horizon_days=args.days,
                        reasoning=args.why or "",
                        now=now,
                    )
            except ValueError as exc:
                print(exc)
                return 1
            print(f"prediction #{pid} recorded; it is checked {args.days} days from the baseline")
            return 0
        if args.action == "lesson":
            with transaction(conn):
                found = journal.set_lesson(conn, args.id or 0, args.why)
            print("lesson saved" if found else f"no prediction #{args.id}")
            return 0 if found else 1
        if args.action == "check":
            with transaction(conn):
                counts = journal.check_due(conn, settings.method, source, _data_now(conn, source))
            print(
                f"checked {counts['checked']}, unresolvable {counts['unresolvable']}, "
                f"still waiting for data {counts['waiting']}"
            )
            return 0
        rows = journal.list_predictions(conn, source, settings.method)
        for p in rows:
            result = (
                "open, due " + to_iso(p["due_day"])[:10]
                if p["status"] == "open"
                else "no data to check"
                if p["status"] == "unresolvable"
                else f"{'right' if p['correct'] else 'wrong'}: it {p['actual']} (x{p['outcome_ratio']:.2f})"
            )
            print(
                f"  #{p['prediction_id']} {to_iso(p['made_at'])[:10]} {p['game_name']}: "
                f"{p['expect']} in {p['horizon_days']}d -> {result}"
            )
        s = journal.summary(rows)
        if s["checked"]:
            method = (
                f"; the method's own call was right on {s['method_correct']} of {s['method_checked']}"
                if s["method_checked"]
                else ""
            )
            print(f"Right on {s['correct']} of {s['checked']} checked{method}.")
        return 0
    finally:
        conn.close()


def cmd_idea(args: argparse.Namespace, settings: Settings) -> int:
    """Idea validation: record an idea, look at the stored evidence around it, decide."""
    taxonomy = load_taxonomy()
    conn = _open(settings, args.db)
    source = settings.source_for(args.db)
    now = SystemClock().now()  # the owner's records are stamped with the real clock

    def pack_for(idea_id: int) -> dict[str, object]:
        return ideas.build_pack(
            conn,
            taxonomy,
            idea_id,
            source=source,
            mode=args.db,
            now=_data_now(conn, source),
            params=settings.method,
            attribution=ATTRIBUTION.get(source, source),
            limitations=limitations(source),
        )

    try:
        if args.action == "list":
            rows = ideas.list_ideas(conn, taxonomy)
            for i in rows:
                tags = ", ".join(t["label"] for t in i["tags"]) or "no tags"
                print(f"  #{i['idea_id']} [{i['status']}] {i['title']}  ({tags})")
            if not rows:
                print('No ideas yet. Add one: mi idea add --title "..." --pitch "..." --tag TERM')
            return 0
        try:
            if args.action == "add":
                with transaction(conn):
                    idea_id = ideas.create(
                        conn,
                        taxonomy,
                        title=args.title or "",
                        pitch=args.pitch or "",
                        notes=args.notes,
                        tags=args.tag or [],
                        now=now,
                    )
                print(
                    f"idea #{idea_id} saved. See the evidence: mi idea show {idea_id} --db {args.db}"
                )
                return 0
            idea = ideas.get(conn, taxonomy, args.id or 0)
            if idea is None:
                print(f"No idea #{args.id}. See `mi idea list`.")
                return 1
            idea_id = int(idea["idea_id"])
            if args.action == "edit":
                with transaction(conn):
                    ideas.update(
                        conn,
                        taxonomy,
                        idea_id,
                        title=args.title if args.title is not None else idea["title"],
                        pitch=args.pitch if args.pitch is not None else idea["pitch"],
                        notes=args.notes if args.notes is not None else idea["notes"],
                        tags=args.tag
                        if args.tag is not None
                        else [t["term"] for t in idea["tags"]],
                        now=now,
                    )
                print(f"idea #{idea_id} updated")
                return 0
            if args.action in ("ref", "unref"):
                game_id = _game_or_none(conn, args.game or 0)
                if game_id is None:
                    return 1
                with transaction(conn):
                    if args.action == "ref":
                        ideas.set_reference(conn, idea_id, game_id, args.note, now)
                        print(f"game {game_id} is now a reference of idea #{idea_id}")
                    elif not ideas.remove_reference(conn, idea_id, game_id):
                        print(f"game {game_id} was not a reference of idea #{idea_id}")
                        return 1
                    else:
                        print(f"game {game_id} removed from idea #{idea_id}")
                return 0
            if args.action in ("decide", "save"):
                if args.action == "decide" and not args.verdict:
                    print("decide needs --verdict pursue|park|drop and --why")
                    return 1
                pack = pack_for(idea_id)
                with transaction(conn):
                    report_id = ideas.save_report(
                        conn,
                        pack,
                        now=now,
                        verdict=args.verdict if args.action == "decide" else None,
                        reasoning=args.why,
                    )
                what = f"verdict '{args.verdict}'" if args.action == "decide" else "evidence"
                print(f"report #{report_id} saved for idea #{idea_id}: {what}, as it stands today")
                return 0
            if args.action == "delete":
                with transaction(conn):
                    ideas.delete(conn, idea_id)
                print(f"idea #{idea_id} deleted, with its references and saved reports")
                return 0
        except ValueError as exc:
            print(exc)
            return 1

        # show / export: the evidence as a Markdown note, live or exactly as saved in a report.
        if args.report is not None:
            report = ideas.get_report(conn, args.report)
            if report is None or int(report["idea_id"]) != idea_id:
                print(f"idea #{idea_id} has no report #{args.report}")
                return 1
            text = ideas.render_markdown(
                report["pack"],
                exported_at=now,
                verdict=report["verdict"],
                reasoning=report["reasoning"],
                decided_at=report["created_at"],
            )
            name = f"idea-{idea_id}-report-{args.report}.md"
        else:
            decided = next(
                (r for r in ideas.list_reports(conn, idea_id) if r["verdict"] is not None), None
            )
            text = ideas.render_markdown(
                pack_for(idea_id),
                exported_at=now,
                verdict=decided["verdict"] if decided else None,
                reasoning=decided["reasoning"] if decided else None,
                decided_at=decided["created_at"] if decided else None,
                decided_on_report=decided["report_id"] if decided else None,
            )
            name = f"idea-{idea_id}.md"
        if args.action == "show":
            print(text)
            return 0
        out = Path(args.out) if args.out else PROJECT_ROOT / "exports" / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
        return 0
    finally:
        conn.close()


def cmd_pack(args: argparse.Namespace, settings: Settings) -> int:
    import json

    taxonomy = load_taxonomy()
    conn = _open(settings, args.db)
    source = settings.source_for(args.db)
    try:
        if args.action == "import":
            if not args.path:
                raise SystemExit("usage: mi pack import RESPONSE.json")
            try:
                data = json.loads(Path(args.path).read_text(encoding="utf-8"))
                with transaction(conn):
                    result = packs.import_response(conn, taxonomy, data, SystemClock().now())
            except (OSError, ValueError) as exc:
                print(f"not imported: {exc}")
                return 1
            print(
                f"{result.stored} suggestion(s) stored as proposed (opinion). Nothing applies until you accept it."
            )
            for line in result.skipped:
                print(f"  skipped {line}")
            return 0
        now = _data_now(conn, source)
        game_ids = [g for g in (repo.find_game(conn, i) for i in args.game or []) if g is not None]
        if not args.game:
            game_ids = packs.select_games(conn, source, category=args.category, limit=args.limit)
        try:
            pack = packs.export_pack(
                conn,
                taxonomy,
                settings,
                source=source,
                mode=args.db,
                game_ids=game_ids,
                now=now,
                attribution=f"{source} data, {args.db} mode",
            )
        except packs.PackRefusedError as exc:
            print(exc, file=sys.stderr)
            return 2
        except ValueError as exc:
            print(exc)
            return 1
        out = (
            Path(args.out)
            if args.out
            else PROJECT_ROOT / "packs" / f"pack-{args.db}-{now // DAY}.json"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes((json.dumps(pack, indent=2) + "\n").encode("utf-8"))
        print(f"Pack with {len(pack['games'])} game(s): {out}")
        print(
            "Give it to an AI assistant, save its answer as JSON, then: mi pack import ANSWER.json"
        )
        return 0
    finally:
        conn.close()


def cmd_serve(args: argparse.Namespace, settings: Settings) -> int:
    # Imported here so that the collector (run every 15 minutes) never loads the web framework.
    import uvicorn

    from marketintel.api.app import create_app

    _open(settings, args.db).close()  # fail early, with a hint, if the database is missing
    print(f"Market Intel ({args.db} data) at http://127.0.0.1:{args.port}  (Ctrl+C to stop)")
    # 127.0.0.1 only: the API has no login because it is never reachable from another machine.
    uvicorn.run(
        create_app(settings, args.db), host="127.0.0.1", port=args.port, log_level="warning"
    )
    return 0


def cmd_health(args: argparse.Namespace, settings: Settings) -> int:
    conn = _open(settings, args.db)
    try:
        report = build_report(conn, settings, settings.source_for(args.db), SystemClock().now())
    finally:
        conn.close()
    print(format_report(report))
    return 1 if (args.strict and report.problems) else 0


def cmd_backup(args: argparse.Namespace, settings: Settings) -> int:
    clock = SystemClock()
    if args.action == "restore":
        if not args.path or not args.to:
            raise SystemExit("usage: mi backup restore PATH --to TARGET [--force]")
        result = verify_backup(Path(args.path))
        if not result.ok:
            print(
                "Refusing to restore a backup that fails verification:",
                *result.problems,
                sep="\n  ",
            )
            return 1
        restore_backup(Path(args.path), Path(args.to), force=args.force)
        print(f"Restored {args.path} -> {args.to}")
        return 0
    conn = _open(settings, args.db)
    try:
        if args.action == "create":
            dest = create_backup(conn, settings.backup_dir, clock, settings.backup_keep)
            result = verify_backup(dest)
            record_verification(conn, dest, result, clock.now())
            print(f"Backup: {dest}\nRestore-verified: {'ok' if result.ok else 'FAILED'}")
            for p in result.problems:
                print(f"  ! {p}")
            return 0 if result.ok else 1
        path = Path(args.path) if args.path else latest_backup(settings.backup_dir, args.db)
        if path is None:
            print("No backup found.")
            return 1
        result = verify_backup(path)
        record_verification(conn, path, result, clock.now())
        print(f"{path}: {'ok' if result.ok else 'FAILED'}")
        for p in result.problems:
            print(f"  ! {p}")
        return 0 if result.ok else 1
    finally:
        conn.close()


def cmd_watch(args: argparse.Namespace, settings: Settings) -> int:
    conn = _open(settings, args.db)
    try:
        if args.action == "list":
            for gid, place, name, added in conn.execute(
                "SELECT g.game_id, g.place_id, (SELECT name FROM game_metadata m WHERE"
                " m.game_id = g.game_id ORDER BY ingested_at DESC LIMIT 1), w.added_at"
                " FROM watchlist_items w JOIN games g ON g.game_id = w.game_id ORDER BY w.added_at"
            ):
                print(f"  game {gid:<6} place {place}  {name}  (since {to_iso(added)})")
            return 0
        game_id = repo.find_game(conn, args.id)
        if game_id is None:
            print(f"No tracked game with id {args.id} (it must appear in a list first).")
            return 1
        with transaction(conn):
            if args.action == "add":
                repo.watch(conn, game_id, SystemClock().now(), note=args.note)
                repo.set_tier(conn, game_id, "hot", "watchlist", SystemClock().now())
            else:
                repo.unwatch(conn, game_id)
        print(f"{args.action}: game {game_id}")
        return 0
    finally:
        conn.close()


def cmd_game(args: argparse.Namespace, settings: Settings) -> int:
    conn = _open(settings, args.db)
    source = settings.source_for(args.db)
    try:
        game_id = repo.find_game(conn, args.id)
        if game_id is None:
            print(f"No game with id {args.id}.")
            return 1
        ref = repo.game_ref(conn, game_id)
        g = conn.execute("SELECT * FROM games WHERE game_id = ?", (game_id,)).fetchone()
        print(f"{ref.name}  (game {game_id}, place {ref.place_id}, universe {ref.universe_id})")
        print(
            f"  tier {g['tier']} ({g['tier_reason']}); first discovered {to_iso(g['first_discovered_at'])}"
            f" via {g['first_discovered_via']}"
        )
        as_of = parse_iso(args.as_of) if args.as_of else None
        if args.as_of and as_of is None:
            raise SystemExit(f"can't parse --as-of {args.as_of!r}")
        pts = repo.series_points(conn, game_id, source, args.resolution, as_known_at=as_of)
        label = f"as known at {to_iso(as_of)}" if as_of else "current"
        if not pts:
            print(f"  no {args.resolution} series ({label})")
            return 0
        vals = [p.players_avg for p in pts if p.players_avg is not None]
        print(
            f"  {args.resolution} series ({label}): {len(pts)} buckets "
            f"{to_iso(pts[0].bucket_start)} .. {to_iso(pts[-1].bucket_start)}"
        )
        if vals:
            print(
                f"  players avg: min {min(vals):.0f}  mean {sum(vals) / len(vals):.0f}  "
                f"max {max(vals):.0f}  latest {vals[-1]:.0f}"
            )
        for p in pts[-args.tail :]:
            print(f"    {to_iso(p.bucket_start)}  avg={p.players_avg}  peak={p.players_peak}")
        truth = conn.execute(
            "SELECT pattern FROM synthetic_truth WHERE place_id = ?", (ref.place_id,)
        ).fetchone()
        if truth is not None:
            print(f"  [synthetic ground truth: pattern = {truth[0]}]")
        return 0
    finally:
        conn.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mi", description="Market Intel: game market research tool")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--config", type=Path, help="settings file (default config/settings.toml)")
    sub = p.add_subparsers(dest="command", required=True)

    def db_opt(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--db", choices=("demo", "live"), default="demo", help="which database (default: demo)"
        )

    sp = sub.add_parser("init", help="create an empty database")
    db_opt(sp)
    sp.set_defaults(func=cmd_init)

    demo = sub.add_parser("demo", help="synthetic demo data").add_subparsers(
        dest="demo_cmd", required=True
    )
    sp = demo.add_parser("seed", help="build demo.db by simulating collection")
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--games", type=int, default=600)
    sp.add_argument(
        "--days", type=int, default=14, help="simulated days (the market index needs 11 or more)"
    )
    sp.add_argument("--force", action="store_true", help="replace an existing demo.db")
    sp.add_argument("--verbose", action="store_true")
    sp.set_defaults(func=cmd_demo_seed)

    sp = sub.add_parser("collect", help="run due collection jobs")
    sp.add_argument("--source", choices=("synthetic", "ccucheck"), default="synthetic")
    sp.add_argument(
        "--job", action="append", choices=JOB_NAMES, help="run only this job (repeatable)"
    )
    sp.add_argument("--due", action="store_true", help="run due jobs (the default)")
    sp.add_argument("--dry-run", action="store_true", help="show what would run; send nothing")
    sp.set_defaults(func=cmd_collect)

    sp = sub.add_parser("analyze", help="compute trend scores and category lists")
    sp.add_argument("--top", type=int, default=5, help="games to print per category")
    db_opt(sp)
    sp.set_defaults(func=cmd_analyze)

    sp = sub.add_parser(
        "validate", help="check the method against the demo's planted patterns (demo data only)"
    )
    sp.add_argument("--evaluations", type=int, default=4, help="how many past dates to score")
    sp.add_argument("--step-days", type=int, default=3, help="days between those dates")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("tag", help="gameplay tags: suggest from names, list, add, reject")
    sp.add_argument("action", choices=("auto", "list", "add", "reject", "clear", "terms", "audit"))
    sp.add_argument("id", type=int, nargs="?", default=0, help="game id, place id or universe id")
    sp.add_argument("term", nargs="?", help="a taxonomy term key (see `mi tag terms`)")
    sp.add_argument(
        "--samples", type=int, default=0, help="audit: also print this many matched names each"
    )
    db_opt(sp)
    sp.set_defaults(func=cmd_tag)

    sp = sub.add_parser("tags", help="demand per tag from the latest scoring run")
    db_opt(sp)
    sp.set_defaults(func=cmd_tags)

    sp = sub.add_parser("note", help="play notes: what you found when playing a game")
    sp.add_argument("action", choices=("add", "list"))
    sp.add_argument("id", type=int)
    sp.add_argument("--text")
    sp.add_argument("--minutes", type=int)
    sp.add_argument("--rating", type=int, choices=(1, 2, 3, 4, 5))
    sp.add_argument(
        "--tag", action="append", help="a taxonomy term seen while playing (repeatable)"
    )
    db_opt(sp)
    sp.set_defaults(func=cmd_note)

    sp = sub.add_parser("journal", help="Games to Watch: predictions, checked when due")
    sp.add_argument("action", choices=("add", "check", "list", "lesson"))
    sp.add_argument("id", type=int, nargs="?", help="game id (add) or prediction id (lesson)")
    sp.add_argument("--expect", choices=("grow", "hold", "fall"))
    sp.add_argument("--days", type=int, default=14, choices=journal.HORIZONS)
    sp.add_argument("--why", help="your reasoning (add) or what you learned (lesson)")
    db_opt(sp)
    sp.set_defaults(func=cmd_journal)

    sp = sub.add_parser("idea", help="idea validation: the stored evidence around a game idea")
    sp.add_argument(
        "action",
        choices=(
            "add",
            "list",
            "show",
            "edit",
            "ref",
            "unref",
            "decide",
            "save",
            "export",
            "delete",
        ),
    )
    sp.add_argument("id", type=int, nargs="?", help="idea id")
    sp.add_argument("game", type=int, nargs="?", help="game id (ref, unref)")
    sp.add_argument("--title")
    sp.add_argument("--pitch", help="what the player does, in a sentence or two")
    sp.add_argument("--notes")
    sp.add_argument(
        "--tag", action="append", help="a taxonomy term (repeatable; see `mi tag terms`)"
    )
    sp.add_argument("--note", help="why this game is a reference (ref)")
    sp.add_argument("--verdict", choices=ideas.VERDICTS)
    sp.add_argument("--why", help="your reasoning for the verdict")
    sp.add_argument("--report", type=int, help="show or export this saved report, not today's")
    sp.add_argument("--out", help="where to write the note (default: exports/)")
    db_opt(sp)
    sp.set_defaults(func=cmd_idea)

    sp = sub.add_parser(
        "pack", help="evidence packs for AI tag suggestions (no AI runs in this tool)"
    )
    sp.add_argument("action", choices=("export", "import"))
    sp.add_argument("path", nargs="?", help="the response file to import")
    sp.add_argument(
        "--game", type=int, action="append", help="put this game in the pack (repeatable)"
    )
    sp.add_argument("--category", help="take games from this category list")
    sp.add_argument("--limit", type=int, default=30)
    sp.add_argument("--out", help="where to write the pack (default: packs/)")
    db_opt(sp)
    sp.set_defaults(func=cmd_pack)

    sp = sub.add_parser("serve", help="run the local API and dashboard (127.0.0.1 only)")
    sp.add_argument("--port", type=int, default=8000)
    db_opt(sp)
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("health", help="collection health and coverage")
    db_opt(sp)
    sp.add_argument("--strict", action="store_true", help="exit 1 if any problem is found")
    sp.set_defaults(func=cmd_health)

    sp = sub.add_parser("backup", help="create, verify or restore backups")
    sp.add_argument("action", choices=("create", "verify", "restore"))
    sp.add_argument("path", nargs="?")
    sp.add_argument("--to", help="restore target path")
    sp.add_argument("--force", action="store_true")
    db_opt(sp)
    sp.set_defaults(func=cmd_backup)

    sp = sub.add_parser("watch", help="manage the watchlist (watched games are always hot)")
    sp.add_argument("action", choices=("add", "remove", "list"))
    sp.add_argument("id", type=int, nargs="?", default=0)
    sp.add_argument("--note")
    db_opt(sp)
    sp.set_defaults(func=cmd_watch)

    sp = sub.add_parser(
        "count",
        help="player counts that look unusual (bots or idle players), and your own mark",
    )
    sp.add_argument("action", choices=("list", "distrust", "trust", "clear"))
    sp.add_argument("id", type=int, nargs="?", default=0, help="game id, place id or universe id")
    sp.add_argument("--note", help="why (kept with the mark)")
    db_opt(sp)
    sp.set_defaults(func=cmd_count)

    sp = sub.add_parser("game", help="show one game's stored series")
    sp.add_argument("id", type=int, help="game id, place id or universe id")
    sp.add_argument("--resolution", choices=("10min", "hour", "day"), default="hour")
    sp.add_argument("--as-of", help="show what was known at this UTC time (ISO-8601)")
    sp.add_argument("--tail", type=int, default=5)
    db_opt(sp)
    sp.set_defaults(func=cmd_game)
    return p


def safe_output() -> None:
    """Never let a game's name crash a command.

    Real Roblox names are full of emoji. A Windows console (or a redirected file) that uses an
    older character set cannot print them, and Python would stop with an error half-way through
    a report. With ``errors="replace"`` such a character is shown as ``?`` instead.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")


def main(argv: Sequence[str] | None = None) -> int:
    safe_output()
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(args.config)
        if getattr(args, "source", None) is not None:
            mode_for_source(args.source)  # validates early
        result: int = args.func(args, settings)
        return result
    except (ConfigError, ModeError, FileExistsError) as exc:  # refused: nothing was changed
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
