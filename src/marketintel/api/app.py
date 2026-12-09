"""The local REST API (FastAPI) that the dashboard reads from.

How it works
------------
* **Local only.** ``mi serve`` binds to 127.0.0.1. The app also refuses requests whose ``Host``
  header is not this machine, which stops a web page elsewhere from reaching the API through a
  DNS trick. There is no login because nothing leaves the computer.
* **Read-only for collected data.** Every ``GET`` opens the database in SQLite's read-only
  mode, so a bug in a query cannot change stored data. The only writes are the **owner's own
  records**: the watchlist, tag decisions, play notes and journal predictions. No request can
  change a collected value or a score.
* **Writes must come from this machine's own pages.** A request that changes something is
  refused if it carries an ``Origin`` header naming any other site.
* **One connection per request**, opened and closed inside the route. SQLite connections must
  not be shared between threads, and FastAPI runs each request on a worker thread.
* **The contract is the OpenAPI document** FastAPI generates from ``api/schemas.py``
  (``/api/openapi.json``, browsable at ``/api/docs``).
* If the built dashboard exists (``web/dist``), it is served from ``/`` by the same process.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from marketintel import __version__
from marketintel.analysis.categories import CATEGORIES, TITLES
from marketintel.analysis.engine import data_now, latest_run
from marketintel.api import queries, schemas
from marketintel.config import PROJECT_ROOT, Settings
from marketintel.db.connection import connect, transaction
from marketintel.db.mode import Mode, open_database
from marketintel.gameplay import ideas, journal, notes, tagging, trust
from marketintel.gameplay.taxonomy import Taxonomy, load_taxonomy
from marketintel.health import build_report
from marketintel.timeutil import Clock, SystemClock, to_iso

DEFAULT_STATIC = PROJECT_ROOT / "web" / "dist"
# The Vite dev server (npm run dev) runs on another port, so the browser needs permission to call us.
DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]

CategoryKey = Literal[
    "early_signal",
    "rapid_breakout",
    "sustained_growth",
    "small_high_potential",
    "established",
    "declining",
    "resurgence",
]


def create_app(
    settings: Settings,
    db: Mode = "demo",
    *,
    static_dir: Path | None = DEFAULT_STATIC,
    clock: Clock | None = None,
    taxonomy: Taxonomy | None = None,
) -> FastAPI:
    source = settings.source_for(db)
    path = settings.db_path(db)
    wall = clock or SystemClock()
    params = settings.method
    terms = taxonomy or load_taxonomy()
    if path.exists():  # bring an older database up to the current schema once, at start-up
        open_database(path, db, wall.now()).close()

    app = FastAPI(
        title="Market Intel API",
        version=__version__,
        description="Local, private API over the Market Intel database. Times are Unix seconds (UTC).",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=DEV_ORIGINS,
        allow_methods=["GET", "PUT", "POST", "DELETE"],
        allow_headers=["content-type"],
    )

    @app.middleware("http")
    async def writes_only_from_our_own_pages(request: Request, call_next: Any) -> Any:
        # A browser attaches `Origin` to requests a page makes to another site. Refusing foreign
        # origins on anything that changes data stops a page elsewhere from writing here, even
        # with a request shape that browsers send without asking first.
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin is not None and origin not in DEV_ORIGINS:
                host = origin.split("://", 1)[-1].split(":", 1)[0]
                if host not in ("127.0.0.1", "localhost", "testserver"):
                    return JSONResponse(
                        {"detail": "writes are only accepted from this machine"}, 403
                    )
        return await call_next(request)

    @contextmanager
    def reading() -> Iterator[sqlite3.Connection]:
        if not path.exists():
            hint = "mi demo seed" if db == "demo" else "mi init --db live"
            raise HTTPException(503, f"the {db} database does not exist yet (run `{hint}`)")
        conn = connect(path, readonly=True)
        try:
            yield conn
        finally:
            conn.close()

    def now_for(conn: sqlite3.Connection) -> int:
        return data_now(conn, source, wall.now())

    def require_game(conn: sqlite3.Connection, game_id: int) -> None:
        if conn.execute("SELECT 1 FROM games WHERE game_id = ?", (game_id,)).fetchone() is None:
            raise HTTPException(404, f"no game {game_id}")

    @contextmanager
    def writing() -> Iterator[sqlite3.Connection]:
        """A writable connection inside one transaction, for the owner's own records.

        A ``ValueError`` from the rules (an unknown term, an empty note, a prediction that could
        never be checked) becomes a 422 with the rule's own message.
        """
        if not path.exists():
            raise HTTPException(503, f"the {db} database does not exist yet")
        conn = open_database(path, db, wall.now())
        try:
            with transaction(conn):
                yield conn
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            conn.close()

    # ----------------------------------------------------------------- overview & categories

    @app.get("/api/meta", response_model=schemas.Meta, tags=["overview"])
    def get_meta() -> Any:
        """What this database is (demo or live), how fresh it is, and the latest score run."""
        with reading() as conn:
            return queries.meta(conn, source, db, now_for(conn), params)

    @app.get("/api/overview", response_model=schemas.Overview, tags=["overview"])
    def get_overview() -> Any:
        """The top five of every category, plus the market index."""
        with reading() as conn:
            return queries.overview(conn, source, db, now_for(conn), params)

    @app.get("/api/categories/{key}", response_model=schemas.Category, tags=["categories"])
    def get_category(
        key: CategoryKey,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Any:
        """One category's ranked list, each game with its explanation."""
        with reading() as conn:
            return queries.category(conn, source, key, params, limit=limit, offset=offset)

    @app.get("/api/market-index", response_model=list[schemas.IndexPoint], tags=["overview"])
    def get_market_index() -> Any:
        with reading() as conn:
            return queries.market_index(conn, source)

    # ----------------------------------------------------------------- games

    @app.get("/api/games", response_model=schemas.GamesPage, tags=["games"])
    def list_games(
        q: Annotated[str, Query(max_length=100)] = "",
        sort: Literal["players", "growth", "trend", "momentum", "name"] = "players",
        order: Literal["asc", "desc"] = "desc",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Any:
        """Search by name or id, or browse every tracked game with its latest scores."""
        with reading() as conn:
            return queries.games(
                conn, source, q=q, sort=sort, descending=order == "desc", limit=limit, offset=offset
            )

    @app.get("/api/games/{game_id}", response_model=schemas.GameDetail, tags=["games"])
    def get_game(game_id: int) -> Any:
        with reading() as conn:
            detail = queries.game_detail(conn, source, game_id, terms, params)
        if detail is None:
            raise HTTPException(404, f"no game {game_id}")
        return detail

    @app.get("/api/games/{game_id}/series", response_model=schemas.Series, tags=["games"])
    def get_series(
        game_id: int,
        resolution: Literal["hour", "day"] = "day",
        days: Annotated[int, Query(ge=1, le=400)] = 30,
    ) -> Any:
        """A game's player counts. Missing buckets are absent, never zero."""
        with reading() as conn:
            require_game(conn, game_id)
            return queries.series(conn, source, game_id, resolution, days, now_for(conn), params)

    @app.get("/api/compare", response_model=schemas.Compare, tags=["games"])
    def get_compare(
        ids: Annotated[str, Query(description="2 to 8 game ids, comma-separated")],
        days: Annotated[int, Query(ge=7, le=120)] = 30,
    ) -> Any:
        """Daily series of several games on one shared time axis."""
        try:
            game_ids = list(dict.fromkeys(int(x) for x in ids.split(",") if x.strip()))
        except ValueError:
            raise HTTPException(422, "ids must be whole numbers separated by commas") from None
        if not 1 <= len(game_ids) <= 8:
            raise HTTPException(422, "give between 1 and 8 game ids")
        with reading() as conn:
            return queries.compare(conn, source, game_ids, days, now_for(conn), params)

    # ----------------------------------------------------------------- watchlist (the only writes)

    @app.get("/api/watchlist", response_model=list[schemas.WatchItem], tags=["watchlist"])
    def get_watchlist() -> Any:
        with reading() as conn:
            return queries.watchlist(conn, source)

    @app.put("/api/watchlist/{game_id}", status_code=204, tags=["watchlist"])
    def put_watch(game_id: int, body: schemas.WatchRequest) -> Response:
        """Watch a game (or change its note). Watched games are followed hourly."""
        with reading() as conn:
            require_game(conn, game_id)
        conn = open_database(path, db, wall.now())
        try:
            with transaction(conn):
                queries.set_watch(conn, game_id, body.note, wall.now())
        finally:
            conn.close()
        return Response(status_code=204)

    @app.delete("/api/watchlist/{game_id}", status_code=204, tags=["watchlist"])
    def delete_watch(game_id: int) -> Response:
        with reading() as conn:
            require_game(conn, game_id)
        conn = open_database(path, db, wall.now())
        try:
            with transaction(conn):
                queries.remove_watch(conn, game_id)
        finally:
            conn.close()
        return Response(status_code=204)

    # ----------------------------------------------------------------- gameplay tags (Phase 3)

    @app.get("/api/taxonomy", response_model=schemas.Taxonomy, tags=["tags"])
    def get_taxonomy() -> Any:
        """The vocabulary: facets and their terms."""
        return queries.taxonomy_tree(terms)

    @app.get("/api/tags", response_model=list[schemas.TagDemand], tags=["tags"])
    def get_tags() -> Any:
        """Demand per tag from the latest score run. Tags with too few games are left out."""
        with reading() as conn:
            return queries.tag_demand(conn, source, terms)

    @app.get("/api/tags/{term}", response_model=schemas.TagDetail, tags=["tags"])
    def get_tag(term: str) -> Any:
        if term not in terms:
            raise HTTPException(404, f"no taxonomy term {term!r}")
        with reading() as conn:
            return queries.tag_detail(conn, source, terms, term, params)

    @app.get("/api/tag-proposals", response_model=list[schemas.TagProposal], tags=["tags"])
    def get_tag_proposals() -> Any:
        """AI suggestions waiting for the owner's yes or no."""
        with reading() as conn:
            return queries.tag_proposals(conn, source, terms)

    @app.put("/api/games/{game_id}/tags/{term}", status_code=204, tags=["tags"])
    def put_tag_decision(game_id: int, term: str, body: schemas.TagDecisionRequest) -> Response:
        """Accept or reject a term for a game, or withdraw the verdict (``null``)."""
        with reading() as conn:
            require_game(conn, game_id)
        with writing() as conn:
            tagging.decide(conn, terms, game_id, term, body.decision, wall.now())
        return Response(status_code=204)

    @app.put("/api/games/{game_id}/count-mark", status_code=204, tags=["games"])
    def put_count_mark(game_id: int, body: schemas.CountMarkRequest) -> Response:
        """Say whether you trust a game's player count, or withdraw that (``null``).

        ``distrust`` leaves the game out of the trusted tag totals; ``trust`` keeps it in even
        if the method flags its count as unusual. Totals follow at the next scoring run.
        """
        with reading() as conn:
            require_game(conn, game_id)
        with writing() as conn:
            if body.mark is None:
                trust.clear_mark(conn, game_id)
            else:
                trust.set_mark(conn, game_id, body.mark, now=wall.now(), note=body.note)
        return Response(status_code=204)

    # ----------------------------------------------------------------- play notes (Phase 3)

    @app.post(
        "/api/games/{game_id}/notes",
        response_model=schemas.Created,
        status_code=201,
        tags=["notes"],
    )
    def post_note(game_id: int, body: schemas.PlayNoteRequest) -> Any:
        with reading() as conn:
            require_game(conn, game_id)
        with writing() as conn:
            session_id = notes.add_session(
                conn,
                terms,
                game_id,
                notes=body.notes,
                now=wall.now(),
                played_at=body.played_at,
                minutes=body.minutes,
                rating=body.rating,
                tags=body.tags,
            )
        return {"id": session_id}

    @app.delete("/api/notes/{session_id}", status_code=204, tags=["notes"])
    def delete_note(session_id: int) -> Response:
        with writing() as conn:
            found = notes.delete_session(conn, session_id)
        if not found:
            raise HTTPException(404, f"no play note {session_id}")
        return Response(status_code=204)

    # ----------------------------------------------------------------- journal (Phase 3)

    @app.get("/api/journal", response_model=schemas.Journal, tags=["journal"])
    def get_journal() -> Any:
        """Every prediction with its outcome, and the hit rates so far."""
        with reading() as conn:
            return queries.journal_page(conn, source, params)

    @app.post("/api/journal", response_model=schemas.Created, status_code=201, tags=["journal"])
    def post_prediction(body: schemas.PredictionRequest) -> Any:
        """Record a prediction. It is stamped with the server's clock and cannot be backdated."""
        with reading() as conn:
            require_game(conn, body.game_id)
        with writing() as conn:
            prediction_id = journal.create(
                conn,
                params,
                source,
                body.game_id,
                expect=body.expect,
                horizon_days=body.horizon_days,
                reasoning=body.reasoning,
                now=wall.now(),
            )
        return {"id": prediction_id}

    @app.put("/api/journal/{prediction_id}/lesson", status_code=204, tags=["journal"])
    def put_lesson(prediction_id: int, body: schemas.LessonRequest) -> Response:
        with writing() as conn:
            found = journal.set_lesson(conn, prediction_id, body.lesson)
        if not found:
            raise HTTPException(404, f"no prediction {prediction_id}")
        return Response(status_code=204)

    # ----------------------------------------------------------------- ideas (Phase 4)

    def idea_pack(conn: sqlite3.Connection, idea_id: int) -> dict[str, Any]:
        """The evidence for one idea as the database stands now (read-only)."""
        if not ideas.exists(conn, idea_id):
            raise HTTPException(404, f"no idea {idea_id}")
        return ideas.build_pack(
            conn,
            terms,
            idea_id,
            source=source,
            mode=db,
            now=now_for(conn),
            params=params,
            attribution=queries.ATTRIBUTION.get(source, source),
            limitations=queries.limitations(source),
        )

    def require_idea(idea_id: int) -> None:
        with reading() as conn:
            if not ideas.exists(conn, idea_id):
                raise HTTPException(404, f"no idea {idea_id}")

    @app.get("/api/ideas", response_model=list[schemas.Idea], tags=["ideas"])
    def get_ideas() -> Any:
        """Every idea with its current status, most recently changed first."""
        with reading() as conn:
            return ideas.list_ideas(conn, terms)

    @app.post("/api/ideas", response_model=schemas.Created, status_code=201, tags=["ideas"])
    def post_idea(body: schemas.IdeaRequest) -> Any:
        with writing() as conn:
            idea_id = ideas.create(
                conn,
                terms,
                title=body.title,
                pitch=body.pitch,
                notes=body.notes,
                tags=body.tags,
                now=wall.now(),
            )
        return {"id": idea_id}

    @app.get("/api/ideas/{idea_id}", response_model=schemas.IdeaDetail, tags=["ideas"])
    def get_idea(idea_id: int) -> Any:
        """One idea, the evidence the database holds for it right now, and its saved reports."""
        with reading() as conn:
            pack = idea_pack(conn, idea_id)
            return {
                "idea": pack["idea"],
                "evidence": pack,
                "reports": ideas.list_reports(conn, idea_id),
            }

    @app.put("/api/ideas/{idea_id}", status_code=204, tags=["ideas"])
    def put_idea(idea_id: int, body: schemas.IdeaRequest) -> Response:
        """Replace an idea's text and tags. Saved reports keep the wording they were made with."""
        with writing() as conn:
            found = ideas.update(
                conn,
                terms,
                idea_id,
                title=body.title,
                pitch=body.pitch,
                notes=body.notes,
                tags=body.tags,
                now=wall.now(),
            )
        if not found:
            raise HTTPException(404, f"no idea {idea_id}")
        return Response(status_code=204)

    @app.delete("/api/ideas/{idea_id}", status_code=204, tags=["ideas"])
    def delete_idea(idea_id: int) -> Response:
        with writing() as conn:
            found = ideas.delete(conn, idea_id)
        if not found:
            raise HTTPException(404, f"no idea {idea_id}")
        return Response(status_code=204)

    @app.put("/api/ideas/{idea_id}/references/{game_id}", status_code=204, tags=["ideas"])
    def put_idea_reference(
        idea_id: int, game_id: int, body: schemas.IdeaReferenceRequest
    ) -> Response:
        """Name a game as a reference for the idea ("like this one"), or change the note on it."""
        require_idea(idea_id)
        with reading() as conn:
            require_game(conn, game_id)
        with writing() as conn:
            ideas.set_reference(conn, idea_id, game_id, body.note, wall.now())
        return Response(status_code=204)

    @app.delete("/api/ideas/{idea_id}/references/{game_id}", status_code=204, tags=["ideas"])
    def delete_idea_reference(idea_id: int, game_id: int) -> Response:
        with writing() as conn:
            found = ideas.remove_reference(conn, idea_id, game_id)
        if not found:
            raise HTTPException(404, f"game {game_id} is not a reference of idea {idea_id}")
        return Response(status_code=204)

    @app.post(
        "/api/ideas/{idea_id}/reports",
        response_model=schemas.Created,
        status_code=201,
        tags=["ideas"],
    )
    def post_idea_report(idea_id: int, body: schemas.IdeaReportRequest) -> Any:
        """Save the evidence as it stands now, with or without a verdict.

        A verdict is stored together with the evidence it was given on and stamped with the
        server's clock. It cannot be backdated and is never edited afterwards.
        """
        with reading() as conn:
            pack = idea_pack(conn, idea_id)
        with writing() as conn:
            report_id = ideas.save_report(
                conn, pack, now=wall.now(), verdict=body.verdict, reasoning=body.reasoning
            )
        return {"id": report_id}

    # ----------------------------------------------------------------- health

    @app.get("/api/health", response_model=schemas.Health, tags=["health"])
    def get_health() -> Any:
        """The same report as `mi health`: jobs, request budget, coverage, backups."""
        with reading() as conn:
            return asdict(build_report(conn, settings, source, now_for(conn)))

    # ----------------------------------------------------------------- exports

    @app.get("/api/export/categories/{key}.csv", tags=["exports"])
    def export_category_csv(key: CategoryKey) -> Response:
        with reading() as conn:
            data = queries.category(conn, source, key, params, limit=200, with_spark=False)
            head = queries.export_header(source, db, now_for(conn), latest_run(conn, source))
        out = io.StringIO()
        for line in head:
            out.write(f"# {line}\n")
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(
            [
                "rank",
                "game_id",
                "place_id",
                "name",
                "genre",
                "score",
                "players_recent",
                "growth_g",
                "growth_vs_market",
                "trend_per_day",
                "resolution",
                "confidence",
                "labels",
            ]
        )
        for m in data["members"]:
            g = m["game"]
            writer.writerow(
                [
                    m["rank"],
                    g["game_id"],
                    g["place_id"],
                    g["name"],
                    g["genre"],
                    _num(m["score"]),
                    _num(m["recent_mean"], 1),
                    _num(m["growth"]),
                    _num(m["growth_relative"]),
                    _num(m["slope14"]),
                    m["basis"],
                    m["confidence"],
                    " ".join(m["labels"]),
                ]
            )
        return _download(out.getvalue(), f"{key}.csv", "text/csv")

    @app.get("/api/export/categories/{key}.md", tags=["exports"])
    def export_category_markdown(key: CategoryKey) -> Response:
        """A Markdown note (with front matter) for a research vault."""
        with reading() as conn:
            now = now_for(conn)
            run = latest_run(conn, source)
            data = queries.category(conn, source, key, params, limit=200, with_spark=False)
            head = queries.export_header(source, db, now, run)
        lines = [
            "---",
            "type: market-intel-export",
            f"category: {key}",
            f"source: {source}",
            f"mode: {db}",
            f"exported: {to_iso(now)}",
            f"method_version: {run['method_version'] if run is not None else 'none'}",
            "---",
            "",
            f"# {TITLES[key]}",
            "",
            *[f"> {line}" for line in head],
            "",
            f"**Rule:** {data['rule']}",
            "",
            f"{data['listed']} listed of {data['eligible']} eligible, {data['tracked']} tracked.",
            "",
        ]
        for m in data["members"]:
            name = m["game"]["name"] or f"game {m['game']['game_id']}"
            lines.append(f"## {m['rank']}. {name}")
            lines.append("")
            lines.append(
                f"Score {m['score']:.2f}, {m['confidence']} confidence, "
                f"{'hourly' if m['basis'] == 'hour' else 'daily'} data."
            )
            lines.append("")
            lines += [f"- {e['text']} *({e['evidence']})*" for e in m["explanation"]]
            lines.append("")
        return _download("\n".join(lines), f"{key}.md", "text/markdown")

    @app.get("/api/export/games/{game_id}.csv", tags=["exports"])
    def export_game_csv(
        game_id: int,
        resolution: Literal["hour", "day"] = "day",
        days: Annotated[int, Query(ge=1, le=400)] = 90,
    ) -> Response:
        with reading() as conn:
            require_game(conn, game_id)
            now = now_for(conn)
            data = queries.series(conn, source, game_id, resolution, days, now, params)
            head = queries.export_header(source, db, now, latest_run(conn, source))
        out = io.StringIO()
        for line in head:
            out.write(f"# {line}\n")
        out.write("# Missing rows mean no reading was recorded. They are not zeros.\n")
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["time_utc", "players_avg", "players_peak", "players_low"])
        for p in data["points"]:
            writer.writerow([to_iso(p["t"]), _num(p["players"], 1), p["peak"], p["low"]])
        return _download(out.getvalue(), f"game-{game_id}-{resolution}.csv", "text/csv")

    @app.get("/api/export/ideas/{idea_id}.md", tags=["exports"])
    def export_idea_markdown(idea_id: int, report_id: int | None = None) -> Response:
        """An idea's evidence as a Markdown note: live, or exactly as saved in one report."""
        with reading() as conn:
            if report_id is not None:
                report = ideas.get_report(conn, report_id)
                if report is None or int(report["idea_id"]) != idea_id:
                    raise HTTPException(404, f"idea {idea_id} has no report {report_id}")
                text = ideas.render_markdown(
                    report["pack"],
                    exported_at=wall.now(),
                    verdict=report["verdict"],
                    reasoning=report["reasoning"],
                    decided_at=report["created_at"],
                )
                name = f"idea-{idea_id}-report-{report_id}.md"
            else:
                pack = idea_pack(conn, idea_id)
                decided = next(
                    (r for r in ideas.list_reports(conn, idea_id) if r["verdict"] is not None), None
                )
                text = ideas.render_markdown(
                    pack,
                    exported_at=wall.now(),
                    verdict=decided["verdict"] if decided else None,
                    reasoning=decided["reasoning"] if decided else None,
                    decided_at=decided["created_at"] if decided else None,
                    decided_on_report=decided["report_id"] if decided else None,
                )
                name = f"idea-{idea_id}.md"
        return _download(text, name, "text/markdown")

    # ----------------------------------------------------------------- the built dashboard

    @app.get("/api/{rest:path}", include_in_schema=False)
    def unknown_api(rest: str) -> Response:
        raise HTTPException(404, f"no such endpoint: /api/{rest}")

    if static_dir is not None and (static_dir / "index.html").exists():
        if (static_dir / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")
        index = static_dir / "index.html"

        @app.get("/{rest:path}", include_in_schema=False)
        def dashboard(rest: str) -> Response:
            # The dashboard is a single-page app: every non-API path gets index.html and the
            # page's own router shows the right screen.
            candidate = (static_dir / rest).resolve()
            if rest and candidate.is_file() and static_dir.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(index)

    else:

        @app.get("/", include_in_schema=False)
        def no_dashboard() -> Response:
            return PlainTextResponse(
                "Market Intel API is running. The dashboard has not been built yet "
                "(see web/README.md). API documentation: /api/docs\n"
            )

    return app


def _num(value: float | None, digits: int = 4) -> str:
    """A number for a CSV cell; unknown stays empty (never 0)."""
    return "" if value is None else f"{value:.{digits}f}"


def _download(text: str, filename: str, media_type: str) -> Response:
    return Response(
        content=text,
        media_type=f"{media_type}; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


__all__ = ["CATEGORIES", "create_app"]
