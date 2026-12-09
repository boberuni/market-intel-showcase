"""The REST API, exercised through FastAPI's in-process test client (no server, no network)."""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from marketintel.analysis.categories import CATEGORIES
from marketintel.analysis.engine import run_analysis
from marketintel.api.app import create_app
from marketintel.config import Settings
from marketintel.db.connection import connect
from marketintel.timeutil import DAY, HOUR

from ..conftest import Seeded


@pytest.fixture(scope="module")
def client(seeded: Seeded) -> Iterator[TestClient]:
    conn = connect(seeded.settings.db_path("demo"))
    run_analysis(conn, seeded.settings.method, "synthetic", seeded.now)
    conn.close()
    with TestClient(create_app(seeded.settings, "demo", static_dir=None)) as c:
        yield c


def _first_member(client: TestClient, category: str = "sustained_growth") -> dict[str, object]:
    members = client.get(f"/api/categories/{category}").json()["members"]
    assert members
    first: dict[str, object] = members[0]
    return first


# ----------------------------------------------------------------------------- overview


def test_meta_says_it_is_demo_data_and_names_the_method(client: TestClient, seeded: Seeded) -> None:
    meta = client.get("/api/meta").json()
    assert meta["mode"] == "demo" and meta["is_demo"] is True and meta["source"] == "synthetic"
    assert meta["data_as_of"] == seeded.now  # the end of the recording, not today's date
    assert "fictional" in meta["attribution"]
    assert meta["score_run"]["method_version"] == seeded.settings.method.version
    assert [c["key"] for c in meta["categories"]] == list(CATEGORIES)
    assert all(c["rule"] and c["eligible"] >= c["listed"] for c in meta["categories"])
    assert any("tracked games only" in line for line in meta["limitations"])


def test_overview_has_every_category_and_the_market_index(client: TestClient) -> None:
    data = client.get("/api/overview").json()
    assert [c["key"] for c in data["categories"]] == list(CATEGORIES)
    assert all(len(c["members"]) <= 5 for c in data["categories"])
    index = data["market_index"]
    assert len(index) >= 10 and index[0]["link"] is None and index[0]["index_value"] == 100
    assert client.get("/api/market-index").json() == index


def test_category_lists_are_ranked_and_explained(client: TestClient) -> None:
    data = client.get("/api/categories/sustained_growth").json()
    assert data["title"] == "Sustained growth" and data["tracked"] >= data["eligible"]
    ranks = [m["rank"] for m in data["members"]]
    assert ranks == list(range(1, len(ranks) + 1)) and len(ranks) == min(data["listed"], 50)
    m = data["members"][0]
    assert m["game"]["name"] and m["slope14"] > 0 and len(m["spark"]) == 14
    assert {line["evidence"] for line in m["explanation"]} <= {
        "observed",
        "derived",
        "inferred",
        "hypothesis",
    }
    page = client.get("/api/categories/sustained_growth?limit=2&offset=1").json()
    assert [x["rank"] for x in page["members"]] == [2, 3]
    assert client.get("/api/categories/not_a_category").status_code == 422
    assert client.get("/api/categories/declining?limit=0").status_code == 422


# ----------------------------------------------------------------------------- games


def test_games_can_be_searched_sorted_and_paged(client: TestClient) -> None:
    everything = client.get("/api/games?limit=200").json()
    assert everything["total"] == len(everything["items"]) > 50
    players = [g["recent_mean"] for g in everything["items"] if g["recent_mean"] is not None]
    assert players == sorted(players, reverse=True)
    # Games without a score sort last whichever way the list is ordered: unknown is not "least".
    for order in ("asc", "desc"):
        items = client.get(f"/api/games?sort=growth&order={order}&limit=200").json()["items"]
        known = [g["growth"] is not None for g in items]
        assert known == sorted(known, reverse=True)

    name = everything["items"][0]["game"]["name"]
    word = name.split()[0]
    found = client.get("/api/games", params={"q": word.lower()}).json()
    assert found["total"] >= 1 and all(word in g["game"]["name"] for g in found["items"])
    place = everything["items"][0]["game"]["place_id"]
    by_id = client.get("/api/games", params={"q": str(place)}).json()
    assert by_id["total"] == 1 and by_id["items"][0]["game"]["name"] == name
    assert client.get("/api/games", params={"q": "100%_nothing"}).json()["total"] == 0
    assert len(client.get("/api/games?limit=3&offset=2").json()["items"]) == 3
    assert client.get("/api/games?sort=bogus").status_code == 422


def test_game_detail_shows_scores_memberships_and_the_planted_pattern(client: TestClient) -> None:
    member = _first_member(client)
    game_id = member["game"]["game_id"]  # type: ignore[index]
    d = client.get(f"/api/games/{game_id}").json()
    assert d["game"]["game_id"] == game_id and d["first_discovered_at"] > 0
    assert d["score"]["components"]["slope14"] == pytest.approx(member["slope14"])
    assert "sustained_growth" in [m["category"] for m in d["memberships"]]
    assert d["memberships"][0]["listed"] >= d["memberships"][0]["rank"]
    assert d["planted_pattern"] in {"sustained", "tiny_rising", "resurgence", "breakout"}
    assert d["stats"]["visits"] is not None and d["watch"] is None
    assert client.get("/api/games/999999").status_code == 404


def test_series_leave_missing_buckets_out_instead_of_zero_filling(client: TestClient) -> None:
    hot = next(
        g for g in client.get("/api/games?limit=200").json()["items"] if g["game"]["tier"] == "hot"
    )
    game_id = hot["game"]["game_id"]
    hourly = client.get(f"/api/games/{game_id}/series?resolution=hour&days=20").json()
    assert hourly["resolution"] == "hour" and hourly["source"] == "synthetic"
    times = [p["t"] for p in hourly["points"]]
    assert times == sorted(times) and all(t % HOUR == 0 for t in times)
    expected = (hourly["end"] - hourly["start"]) // HOUR
    assert 0.9 * expected < len(times) < expected  # the generator leaves about 2-3 % out
    assert all(p["players"] is not None for p in hourly["points"])

    daily = client.get(f"/api/games/{game_id}/series?resolution=day&days=20").json()
    assert daily["basis"] == "hour" and all(p["t"] % DAY == 0 for p in daily["points"])
    assert 15 <= len(daily["points"]) <= 20
    assert client.get("/api/games/999999/series").status_code == 404
    assert client.get(f"/api/games/{game_id}/series?days=0").status_code == 422


def test_compare_puts_games_on_one_time_axis(client: TestClient) -> None:
    ids = [g["game"]["game_id"] for g in client.get("/api/games?limit=3").json()["items"]]
    data = client.get("/api/compare", params={"ids": ",".join(map(str, ids)), "days": 14}).json()
    assert len(data["days"]) == 14 and data["days"] == sorted(data["days"])
    assert [g["game"]["game_id"] for g in data["games"]] == ids
    assert all(len(g["values"]) == 14 for g in data["games"])
    assert client.get("/api/compare?ids=1,x").status_code == 422
    assert client.get("/api/compare?ids=" + ",".join(map(str, range(1, 10)))).status_code == 422
    assert client.get("/api/compare?ids=999999").json()["games"] == []


# ----------------------------------------------------------------------------- watchlist


def test_watchlist_round_trip_is_the_only_write(client: TestClient, seeded: Seeded) -> None:
    cold = next(
        g for g in client.get("/api/games?limit=200").json()["items"] if g["game"]["tier"] != "hot"
    )
    game_id = cold["game"]["game_id"]
    assert client.get("/api/watchlist").json() == []
    assert client.put(f"/api/watchlist/{game_id}", json={"note": "worth a look"}).status_code == 204
    assert client.put(f"/api/watchlist/{game_id}", json={"note": "second note"}).status_code == 204
    items = client.get("/api/watchlist").json()
    assert len(items) == 1 and items[0]["note"] == "second note"
    assert items[0]["row"]["game"]["tier"] == "hot"  # watched games are followed hourly
    assert items[0]["row"]["watched"] is True
    assert client.get(f"/api/games/{game_id}").json()["watch"]["note"] == "second note"

    assert client.delete(f"/api/watchlist/{game_id}").status_code == 204
    assert client.get("/api/watchlist").json() == []
    assert client.put("/api/watchlist/999999", json={}).status_code == 404
    assert client.delete("/api/watchlist/999999").status_code == 404
    assert client.post("/api/games", json={}).status_code == 405  # nothing else accepts writes


# ----------------------------------------------------------------------------- health & exports


def test_health_matches_the_cli_report(client: TestClient) -> None:
    h = client.get("/api/health").json()
    assert h["mode"] == "demo" and h["games_total"] > 0 and h["series_rows"] > 0
    assert {j["job"] for j in h["jobs"]} >= {"charts", "hot_history", "top"}
    assert h["budget_ceiling"] == 800


def test_exports_carry_their_source_and_caveats(client: TestClient) -> None:
    r = client.get("/api/export/categories/sustained_growth.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="sustained_growth.csv"' in r.headers["content-disposition"]
    lines = r.text.splitlines()
    assert lines[0].startswith("# Source: Synthetic demo data")
    assert any("hypotheses" in line for line in lines[:4])
    header = next(i for i, line in enumerate(lines) if line.startswith("rank,"))
    assert lines[header + 1].split(",")[0] == "1"

    md = client.get("/api/export/categories/sustained_growth.md").text
    assert md.startswith("---\ntype: market-intel-export\n") and "mode: demo" in md
    assert "# Sustained growth" in md and "**Rule:**" in md and "*(derived)*" in md

    game_id = _first_member(client)["game"]["game_id"]  # type: ignore[index]
    series = client.get(f"/api/export/games/{game_id}.csv?resolution=hour&days=3").text
    assert "not zeros" in series and "time_utc,players_avg,players_peak,players_low" in series
    assert client.get("/api/export/games/999999.csv").status_code == 404


# ----------------------------------------------------------------------------- safety


def test_requests_for_another_host_are_refused(seeded: Seeded) -> None:
    with TestClient(create_app(seeded.settings, "demo", static_dir=None)) as c:
        assert c.get("/api/meta", headers={"host": "evil.example"}).status_code == 400
        assert c.get("/api/meta", headers={"host": "127.0.0.1"}).status_code == 200


def test_reads_use_a_read_only_connection(seeded: Seeded) -> None:
    conn = connect(seeded.settings.db_path("demo"), readonly=True)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM games")
    conn.close()


def test_missing_database_is_a_clear_503(settings: Settings) -> None:
    with TestClient(create_app(settings, "demo", static_dir=None)) as c:
        r = c.get("/api/meta")
        assert r.status_code == 503 and "mi demo seed" in r.json()["detail"]


def test_api_without_scores_still_answers(settings: Settings) -> None:
    from marketintel.db.mode import open_database

    open_database(settings.db_path("live"), "live", 0).close()
    with TestClient(create_app(settings, "live", static_dir=None)) as c:
        meta = c.get("/api/meta").json()
        assert meta["mode"] == "live" and meta["is_demo"] is False and meta["score_run"] is None
        assert c.get("/api/categories/declining").json()["members"] == []
        assert c.get("/api/games").json() == {"total": 0, "items": []}
        assert c.get("/api/watchlist").json() == []


def test_contract_and_unknown_paths(client: TestClient) -> None:
    spec = client.get("/api/openapi.json").json()
    assert "/api/categories/{key}" in spec["paths"] and "Member" in spec["components"]["schemas"]
    assert client.get("/api/nope").status_code == 404
    assert "has not been built yet" in client.get("/").text


def test_built_dashboard_is_served_with_a_safe_fallback(seeded: Seeded, tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>dashboard</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (dist / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("outside the dashboard folder")
    settings = dataclasses.replace(seeded.settings)
    with TestClient(create_app(settings, "demo", static_dir=dist)) as c:
        assert "dashboard" in c.get("/").text
        assert "dashboard" in c.get("/games/12").text  # page routes fall back to index.html
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert c.get("/favicon.svg").text == "<svg/>"
        assert "outside" not in c.get("/..%2fsecret.txt").text  # no escaping the folder
        assert c.get("/api/meta").status_code == 200


def test_the_dashboards_copy_of_the_contract_is_up_to_date(settings: Settings) -> None:
    """The front end's types are generated from web/openapi.json. If the API changes and that
    file is not regenerated, the dashboard would be compiled against a contract that no longer
    exists. This test makes that a failure here, not a surprise in the browser."""
    import json

    from marketintel.config import PROJECT_ROOT

    committed = json.loads((PROJECT_ROOT / "web" / "openapi.json").read_text(encoding="utf-8"))
    current = create_app(settings, "demo", static_dir=None).openapi()
    assert committed == current, (
        "the API contract changed: run `py -m uv run python scripts/export_openapi.py`, "
        "then `npm run gen:api` in web/"
    )


# ----------------------------------------------------------------------------- Phase 3: gameplay


@pytest.fixture
def own(seeded: Seeded, tmp_path: Path) -> Iterator[tuple[TestClient, Settings]]:
    """A client over a private copy of the database, tagged and scored, for tests that write."""
    from marketintel.gameplay.tagging import auto_tag
    from marketintel.gameplay.taxonomy import load_taxonomy

    settings = dataclasses.replace(seeded.settings, data_dir=tmp_path / "data")
    settings.data_dir.mkdir()
    source = sqlite3.connect(seeded.settings.db_path("demo"))
    target = sqlite3.connect(settings.db_path("demo"))
    source.backup(target)
    source.close()
    target.close()
    conn = connect(settings.db_path("demo"))
    auto_tag(conn, load_taxonomy(), "synthetic", seeded.now)
    run_analysis(conn, settings.method, "synthetic", seeded.now)
    conn.close()
    with TestClient(create_app(settings, "demo", static_dir=None)) as c:
        yield c, settings


def _hot_game(c: TestClient) -> int:
    rows = c.get("/api/games?limit=200").json()["items"]
    return int(
        next(g for g in rows if g["game"]["tier"] == "hot" and g["growth"] is not None)["game"][
            "game_id"
        ]
    )


def test_taxonomy_and_tag_demand(own: tuple[TestClient, Settings]) -> None:
    c, _ = own
    taxonomy = c.get("/api/taxonomy").json()
    assert len(taxonomy["facets"]) == 11 and taxonomy["version"]
    assert sum(len(f["terms"]) for f in taxonomy["facets"]) >= 60
    assert taxonomy["facets"][0]["terms"][0]["description"]

    tags = c.get("/api/tags").json()
    assert len(tags) >= 8 and all(t["games"] >= 5 and t["label"] and t["facet_title"] for t in tags)
    players = [t["players"] for t in tags if t["players"] is not None]
    assert players == sorted(players, reverse=True)

    detail = c.get(f"/api/tags/{tags[0]['term']}").json()
    assert detail["demand"]["games"] == tags[0]["games"] == len(detail["games"])
    assert detail["history"] and detail["history"][-1]["players"] == pytest.approx(
        tags[0]["players"]
    )
    assert detail["description"] and detail["min_games"] == 5
    for row in detail["games"][:3]:
        game_tags = c.get(f"/api/games/{row['game']['game_id']}").json()["tags"]
        assert tags[0]["term"] in [t["term"] for t in game_tags if t["status"] == "applied"]

    rare = c.get("/api/tags/onb_tutorial").json()  # a real term that nothing suggests
    assert rare["demand"] is None and rare["games"] == [] and rare["history"] == []
    assert c.get("/api/tags/not_a_term").status_code == 404


def test_tag_decisions_and_ai_proposals(own: tuple[TestClient, Settings], seeded: Seeded) -> None:
    from marketintel.gameplay.tagging import add_source
    from marketintel.gameplay.taxonomy import load_taxonomy

    c, settings = own
    game_id = _hot_game(c)
    assert (
        c.put(f"/api/games/{game_id}/tags/aud_young", json={"decision": "accepted"}).status_code
        == 204
    )
    tags = {t["term"]: t for t in c.get(f"/api/games/{game_id}").json()["tags"]}
    assert tags["aud_young"]["status"] == "applied" and tags["aud_young"]["decision"] == "accepted"
    assert tags["aud_young"]["sources"] == [] and tags["aud_young"]["evidence"] == "opinion"

    suggested = next(t for t in tags.values() if t["sources"] and t["decision"] is None)
    url = f"/api/games/{game_id}/tags/{suggested['term']}"
    assert c.put(url, json={"decision": "rejected"}).status_code == 204
    after = {t["term"]: t for t in c.get(f"/api/games/{game_id}").json()["tags"]}
    assert after[suggested["term"]]["status"] == "rejected"
    assert c.put(url, json={"decision": None}).status_code == 204  # withdraw the verdict
    again = {t["term"]: t for t in c.get(f"/api/games/{game_id}").json()["tags"]}
    assert again[suggested["term"]]["status"] == "applied"

    assert (
        c.put(f"/api/games/{game_id}/tags/bogus", json={"decision": "accepted"}).status_code == 422
    )
    assert (
        c.put(f"/api/games/{game_id}/tags/aud_young", json={"decision": "maybe"}).status_code == 422
    )
    assert (
        c.put("/api/games/999999/tags/aud_young", json={"decision": "accepted"}).status_code == 404
    )

    conn = connect(settings.db_path("demo"))
    add_source(
        conn,
        load_taxonomy(),
        game_id,
        "rep_events",
        "ai",
        confidence="low",
        reason="<b>guess</b>",
        now=seeded.now,
    )
    conn.close()
    (proposal,) = c.get("/api/tag-proposals").json()
    assert (proposal["game"]["game_id"], proposal["term"], proposal["label"]) == (
        game_id,
        "rep_events",
        "Timed events",
    )
    assert (
        proposal["reason"] == "<b>guess</b>"
    )  # passed through as plain text, for the page to show as text
    listed = {t["term"]: t for t in c.get(f"/api/games/{game_id}").json()["tags"]}
    assert listed["rep_events"]["status"] == "proposed"
    assert (
        c.put(f"/api/games/{game_id}/tags/rep_events", json={"decision": "accepted"}).status_code
        == 204
    )
    assert c.get("/api/tag-proposals").json() == []


def test_play_notes_through_the_api(own: tuple[TestClient, Settings]) -> None:
    c, _ = own
    game_id = _hot_game(c)
    body = {
        "notes": "Clear goal in the first minute.",
        "rating": 4,
        "minutes": 20,
        "tags": ["onb_instant"],
    }
    created = c.post(f"/api/games/{game_id}/notes", json=body)
    assert created.status_code == 201
    detail = c.get(f"/api/games/{game_id}").json()
    (note,) = detail["notes"]
    assert note["session_id"] == created.json()["id"] and note["rating"] == 4
    assert "onb_instant" in [t["term"] for t in detail["tags"] if t["status"] == "applied"]

    empty = c.post(f"/api/games/{game_id}/notes", json={"notes": "   "})
    assert empty.status_code == 422 and "needs some text" in empty.json()["detail"]
    assert (
        c.post(f"/api/games/{game_id}/notes", json={"notes": "x", "tags": ["bogus"]}).status_code
        == 422
    )
    assert c.post("/api/games/999999/notes", json={"notes": "x"}).status_code == 404
    assert len(c.get(f"/api/games/{game_id}").json()["notes"]) == 1  # the failed ones left nothing

    assert c.delete(f"/api/notes/{note['session_id']}").status_code == 204
    assert c.delete(f"/api/notes/{note['session_id']}").status_code == 404
    assert c.get(f"/api/games/{game_id}").json()["notes"] == []


def test_journal_through_the_api(own: tuple[TestClient, Settings]) -> None:
    c, settings = own
    game_id = _hot_game(c)
    page = c.get("/api/journal").json()
    assert page["horizons"] == [7, 14, 28] and page["predictions"] == []
    assert (page["grow_ratio"], page["fall_ratio"]) == (1.2, 0.8) and page["summary"][
        "hit_rate"
    ] is None

    body = {
        "game_id": game_id,
        "expect": "grow",
        "horizon_days": 14,
        "reasoning": "Still accelerating.",
    }
    created = c.post("/api/journal", json=body)
    assert created.status_code == 201
    (p,) = c.get("/api/journal").json()["predictions"]
    assert p["prediction_id"] == created.json()["id"] and p["status"] == "open" and p["game_name"]
    assert p["due_day"] - p["baseline_day"] == 14 * DAY and p["baseline_players"] > 0
    assert p["method_call"] in ("grow", "hold", "fall") and isinstance(p["method_categories"], list)
    assert (
        c.get(f"/api/games/{game_id}").json()["predictions"][0]["prediction_id"]
        == p["prediction_id"]
    )

    odd = c.post("/api/journal", json={**body, "horizon_days": 10})
    assert odd.status_code == 422 and "whole weeks" in odd.json()["detail"]
    assert c.post("/api/journal", json={**body, "reasoning": " "}).status_code == 422
    assert c.post("/api/journal", json={**body, "expect": "moon"}).status_code == 422
    assert c.post("/api/journal", json={**body, "game_id": 999999}).status_code == 404
    conn = connect(settings.db_path("demo"), readonly=True)
    unfollowed = conn.execute(
        "SELECT game_id FROM games WHERE game_id NOT IN (SELECT game_id FROM coverage_windows) LIMIT 1"
    ).fetchone()[0]
    conn.close()
    no_data = c.post("/api/journal", json={**body, "game_id": unfollowed})
    assert no_data.status_code == 422 and "could never be" in no_data.json()["detail"]

    assert (
        c.put(
            f"/api/journal/{p['prediction_id']}/lesson", json={"lesson": "Check the update date."}
        ).status_code
        == 204
    )
    assert c.get("/api/journal").json()["predictions"][0]["lesson"] == "Check the update date."
    assert c.put("/api/journal/999999/lesson", json={"lesson": "x"}).status_code == 404
    assert c.get("/api/journal").json()["summary"]["open"] == 1


def test_writes_from_another_site_are_refused(own: tuple[TestClient, Settings]) -> None:
    c, _ = own
    game_id = _hot_game(c)
    note = {"notes": "x"}
    foreign = c.post(
        f"/api/games/{game_id}/notes", json=note, headers={"origin": "https://evil.example"}
    )
    assert foreign.status_code == 403 and "this machine" in foreign.json()["detail"]
    assert (
        c.put(
            f"/api/watchlist/{game_id}", json={}, headers={"origin": "http://evil.example:8000"}
        ).status_code
        == 403
    )
    assert c.get(f"/api/games/{game_id}").json()["notes"] == []  # nothing was written
    # The dashboard itself, and the development page, are allowed.
    for origin in ("http://localhost:8000", "http://127.0.0.1:8000", "http://localhost:5173"):
        assert (
            c.post(f"/api/games/{game_id}/notes", json=note, headers={"origin": origin}).status_code
            == 201
        )
    assert (
        c.get("/api/meta", headers={"origin": "https://evil.example"}).status_code == 200
    )  # reads change nothing


def test_tag_history_has_one_point_per_day(
    own: tuple[TestClient, Settings], seeded: Seeded
) -> None:
    c, settings = own
    conn = connect(settings.db_path("demo"))
    run_analysis(conn, settings.method, "synthetic", seeded.now)  # a second run on the same day
    run_analysis(conn, settings.method, "synthetic", seeded.now + DAY)  # and one the next day
    conn.close()
    term = c.get("/api/tags").json()[0]["term"]
    history = c.get(f"/api/tags/{term}").json()["history"]
    assert [h["computed_at"] for h in history] == [seeded.now, seeded.now + DAY]


# ----------------------------------------------------------------------------- player counts


def test_the_owner_can_distrust_a_player_count(
    own: tuple[TestClient, Settings], seeded: Seeded
) -> None:
    c, settings = own
    tag = next(t for t in c.get("/api/tags").json() if t["players"] is not None)
    # Before any mark: the demo data has no flat or bot-like counts, so both totals agree.
    assert tag["set_aside_games"] == 0
    assert tag["players_trusted"] == pytest.approx(tag["players"])

    games = c.get(f"/api/tags/{tag['term']}").json()["games"]
    big = max((g for g in games if g["recent_mean"] is not None), key=lambda g: g["recent_mean"])
    game_id = big["game"]["game_id"]
    before = c.get(f"/api/games/{game_id}").json()["count"]
    assert (before["flagged"], before["mark"], before["set_aside"]) == (False, None, False)

    body = {"mark": "distrust", "note": "  the count never moves  "}
    assert c.put(f"/api/games/{game_id}/count-mark", json=body).status_code == 204
    count = c.get(f"/api/games/{game_id}").json()["count"]
    assert (count["mark"], count["note"], count["set_aside"]) == (
        "distrust",
        "the count never moves",
        True,
    )
    assert count["flagged"] is False  # the method's own view is unchanged: this is the owner's word
    # The game carries the mark wherever it is listed, at once.
    row = c.get(f"/api/games?q={game_id}").json()["items"][0]
    assert "count_distrusted" in row["labels"]
    assert "count_distrusted" in c.get(f"/api/games/{game_id}").json()["score"]["labels"]

    # Totals follow at the next scoring run, and are stored both ways.
    conn = connect(settings.db_path("demo"))
    run_analysis(conn, settings.method, "synthetic", seeded.now)
    conn.close()
    after = next(t for t in c.get("/api/tags").json() if t["term"] == tag["term"])
    assert after["set_aside_games"] == 1
    assert after["players"] == pytest.approx(tag["players"])  # the full total still counts it
    assert after["players_trusted"] == pytest.approx(tag["players"] - big["recent_mean"])

    # "trust" keeps a game in; withdrawing the mark puts everything back.
    assert c.put(f"/api/games/{game_id}/count-mark", json={"mark": "trust"}).status_code == 204
    assert c.get(f"/api/games/{game_id}").json()["count"]["set_aside"] is False
    assert c.put(f"/api/games/{game_id}/count-mark", json={"mark": None}).status_code == 204
    cleared = c.get(f"/api/games/{game_id}").json()["count"]
    assert (cleared["mark"], cleared["note"], cleared["marked_at"]) == (None, "", None)

    assert c.put(f"/api/games/{game_id}/count-mark", json={"mark": "maybe"}).status_code == 422
    long_note = {"mark": "distrust", "note": "x" * 501}
    assert c.put(f"/api/games/{game_id}/count-mark", json=long_note).status_code == 422
    assert c.put("/api/games/999999999/count-mark", json={"mark": "trust"}).status_code == 404
