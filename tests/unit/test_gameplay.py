"""Taxonomy matching, tag-level demand and the journal's outcome rules."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from marketintel.analysis.features import Features, StatInputs
from marketintel.analysis.params import MethodParams
from marketintel.analysis.tags import tag_demand
from marketintel.config import ConfigError
from marketintel.gameplay.journal import classify_outcome, model_call, summary
from marketintel.gameplay.taxonomy import load_taxonomy, strip_banners
from marketintel.timeutil import DAY

from .test_trend_features import NOW, features, hourly

P = MethodParams()

# ----------------------------------------------------------------------------- taxonomy


def test_the_shipped_taxonomy_loads_and_is_well_formed() -> None:
    t = load_taxonomy()
    assert t.version and len(t.terms) >= 60 and len(t.facets) == 11
    assert all(term.facet in t.facets for term in t.terms.values())
    assert {term.facet for term in t.terms.values()} == set(t.facets)  # no empty facet
    assert "loop_tycoon" in t and "nonsense" not in t
    assert t.label("loop_tycoon") == "Tycoon" and t.label("gone") == "gone"


def test_keywords_match_whole_words_only() -> None:
    t = load_taxonomy()
    assert t.match_name("Lava Llama Tycoon 7") == {
        "loop_tycoon": "tycoon",
        "theme_animals": "llama",
    }
    assert "col_pets" in t.match_name("Pets! Simulator")  # a plural still matches
    assert "col_pets" not in t.match_name("Carpet Competition")  # "pet" inside a longer word
    assert "loop_tower_defense" in t.match_name("Mega TOWER  DEFENSE")  # case and spacing
    assert "theme_dinosaurs" in t.match_name("Dino-Park")  # punctuation ends a word
    assert t.match_name("Blade Ball") == {}  # a name can say nothing, and then we say nothing
    assert t.match_name(None) == {} and t.match_name("") == {}


def test_provider_genres_map_onto_terms() -> None:
    t = load_taxonomy()
    assert t.match_category("Obby & Platformer") == ["loop_obby"]
    assert t.match_category("  survival ") == ["loop_survival"]
    assert t.match_category("Simulation") == []  # too broad to mean one of our terms
    assert t.match_category(None) == []


def test_two_level_genres_match_through_either_level() -> None:
    t = load_taxonomy()
    assert t.match_category("Simulation > Tycoon") == ["loop_tycoon"]
    assert t.match_category("Simulation > Incremental Simulator") == ["loop_simulator"]
    assert t.match_category("Obby & Platformer > Tower Obby") == ["loop_obby"]  # via the top level
    assert t.match_category("Simulation > Physics Sim") == []  # neither level means one of ours
    # Narrowed on purpose: these top levels also hold games the term does not describe.
    assert t.match_category("Party & Casual > Coloring & Drawing") == []
    assert t.match_category("Party & Casual > Minigame") == ["loop_party"]
    assert t.match_category("Adventure > Exploration") == []
    assert t.match_category("Adventure > Story") == ["loop_adventure"]
    # One label can support two terms: what you do, and with whom.
    assert t.match_category("Shooter > Deathmatch Shooter") == ["loop_shooter", "social_pvp"]


def test_bracketed_news_is_ignored_but_a_bracketed_description_is_kept() -> None:
    assert strip_banners("[UPD] Lava Llama Tycoon") == "Lava Llama Tycoon"
    assert strip_banners("[2x WEEKEND] Otter Obby (NEW MAP)") == "Otter Obby"
    assert strip_banners("Penguin Racing [STAMP HUNT DAY4]") == "Penguin Racing"
    assert strip_banners("【v1.3】 Gecko Garden {Beta}") == "Gecko Garden"
    assert strip_banners("[HORROR] The Quiet Hamster") == "HORROR The Quiet Hamster"
    assert strip_banners("Panda Park (Obby)") == "Panda Park Obby"
    assert strip_banners("[UPDATE]") == "[UPDATE]"  # nothing else left: keep the name whole
    assert strip_banners("Plain Name") == "Plain Name"

    t = load_taxonomy()
    # A driving game is not a catching game because its event banner once said "hunt"...
    assert t.match_name("Penguin Driving [CATCH EVENT DAY 4]") == {
        "act_driving": "driving",
        "theme_animals": "penguin",
    }
    # ...but the whole name is still available to the audit, which counts what was ignored.
    assert "loop_catching" in t.match_name("Penguin Driving [CATCH EVENT DAY 4]", keep_banners=True)
    # A developer's own genre label in brackets is a description, so it counts.
    assert t.match_name("[HORROR] The Quiet House")["loop_horror"] == "horror"
    assert t.match_name("Panda Park (Obby)")["loop_obby"] == "obby"


def test_keywords_removed_in_the_first_real_data_review_stay_removed() -> None:
    """Each of these matched real games whose genres pointed somewhere else (found by reviewing the vocabulary)."""
    t = load_taxonomy()
    assert "loop_horror" not in t.match_name("Escape the Llama Prison")
    assert "loop_sandbox" not in t.match_name("Build a Penguin")
    assert "loop_catching" not in t.match_name("Great Otter Hunt")
    assert "act_hatching" not in t.match_name("Steal an Egg")
    assert "act_fishing" not in t.match_name("Fish Tycoon")
    assert "loop_adventure" not in t.match_name("Hamster Adventure")
    # The specific forms still match.
    assert "act_hatching" in t.match_name("Hatch a Gecko")
    assert "act_fishing" in t.match_name("Fishing Frenzy")
    assert "loop_catching" in t.match_name("Catch a Panda")
    assert "loop_sandbox" in t.match_name("Otter Sandbox")


def test_taxonomy_file_errors_are_explained(tmp_path: Path) -> None:
    def load(text: str) -> None:
        path = tmp_path / "t.toml"
        path.write_text(text, encoding="utf-8")
        load_taxonomy(path)

    good = 'version = "1"\n[facets]\ncore = "Core"\n'
    with pytest.raises(ConfigError, match="not found"):
        load_taxonomy(tmp_path / "missing.toml")
    with pytest.raises(ConfigError, match="not valid TOML"):
        load("version = ")
    with pytest.raises(ConfigError, match="version"):
        load('[facets]\ncore = "Core"\n')
    with pytest.raises(ConfigError, match="facets"):
        load('version = "1"\n')
    with pytest.raises(ConfigError, match="no terms"):
        load(good)
    with pytest.raises(ConfigError, match="not listed under"):
        load(good + '[terms.a]\nfacet = "nope"\nlabel = "A"\ndescription = "d"\n')
    with pytest.raises(ConfigError, match="label"):
        load(good + '[terms.a]\nfacet = "core"\ndescription = "d"\n')
    with pytest.raises(ConfigError, match="description"):
        load(good + '[terms.a]\nfacet = "core"\nlabel = "A"\n')
    with pytest.raises(ConfigError, match="unknown setting"):
        load(good + '[terms.a]\nfacet = "core"\nlabel = "A"\ndescription = "d"\nkeyword = ["x"]\n')
    with pytest.raises(ConfigError, match="list of non-empty strings"):
        load(good + '[terms.a]\nfacet = "core"\nlabel = "A"\ndescription = "d"\nkeywords = "x"\n')
    with pytest.raises(ConfigError, match="lower-case"):
        load(good + '[terms.Bad-Key]\nfacet = "core"\nlabel = "A"\ndescription = "d"\n')


# ----------------------------------------------------------------------------- tag demand


def _game(game_id: int, before: float, after: float, likes: float = 80.0) -> Features:
    return features(
        hourly(lambda d: after if d >= -4 else before),
        game_id=game_id,
        stats=StatInputs(likes_percent=likes),
        updates=(NOW - game_id * DAY,),
    )


def test_tag_demand_adds_players_first_and_reports_concentration() -> None:
    fs = [_game(1, 1000, 3000), _game(2, 500, 500), _game(3, 200, 100), _game(4, 100, 100)]
    fs += [_game(5, 50, 50), _game(6, 4000, 4000)]
    tags = {1: {"a"}, 2: {"a"}, 3: {"a"}, 4: {"a"}, 5: {"a", "b"}, 6: {"b"}, 99: {"a"}}
    rows = {d.term: d for d in tag_demand(fs, tags, now=NOW, params=P)}

    assert set(rows) == {"a"}  # "b" has 2 games: fewer than tag_min_games, so it is not reported
    a = rows["a"]
    assert (a.games, a.scored) == (6, 5)  # game 99 is tagged but has no series
    recent = sum(f.recent_mean or 0.0 for f in fs[:5])
    baseline = sum(f.baseline_mean or 0.0 for f in fs[:5])
    assert a.players == pytest.approx(recent)
    assert a.growth == pytest.approx(math.log((recent + P.k) / (baseline + P.k)))
    assert a.growth > 0  # the one big riser outweighs the small faller: players, not game counts
    assert a.growing_share == pytest.approx(1 / 5)  # ...but only one game in five is growing
    assert a.top3_share == pytest.approx(
        sum(sorted(f.recent_mean or 0.0 for f in fs[:5])[-3:]) / recent
    )
    assert a.hhi is not None and 1 / 5 < a.hhi < 1  # dominated by one game, not a monopoly
    assert a.players_share == pytest.approx(recent / sum(f.recent_mean or 0.0 for f in fs))
    assert a.median_likes == 80.0
    assert a.median_update_age_days == pytest.approx(3.0)
    assert a.growth_relative is None  # no market index was given: absent, not zero
    assert a.new_entrants == 0


def test_tag_demand_gives_no_growth_without_enough_scored_games() -> None:
    short = [features(hourly(lambda d: 900.0, days=6), game_id=i) for i in range(1, 6)]
    row = tag_demand(short, {i: {"a"} for i in range(1, 6)}, now=NOW, params=P)[0]
    assert (row.games, row.scored) == (5, 0)
    assert row.growth is None and row.growing_share is None
    assert tag_demand([], {}, now=NOW, params=P) == []


# ----------------------------------------------------------------------------- journal rules


def test_outcomes_use_plain_ratios_with_a_band_for_held() -> None:
    assert classify_outcome(1.2, P) == "grow" and classify_outcome(1.19, P) == "hold"
    assert classify_outcome(0.8, P) == "fall" and classify_outcome(0.81, P) == "hold"
    assert classify_outcome(1.0, P) == "hold"


def test_the_methods_own_call_comes_from_its_momentum_at_the_time() -> None:
    assert model_call({"momentum": 0.5}, P) == "grow"
    assert model_call({"momentum": -0.5}, P) == "fall"
    assert model_call({"momentum": 0.05}, P) == "hold"
    assert model_call({"momentum": None}, P) is None and model_call({}, P) is None


def test_summary_counts_unresolvable_separately_and_compares_with_the_method() -> None:
    def p(
        status: str, correct: bool | None, actual: str | None, call: str | None
    ) -> dict[str, object]:
        return {"status": status, "correct": correct, "actual": actual, "method_call": call}

    s = summary(
        [
            p("checked", True, "grow", "grow"),
            p("checked", False, "hold", "hold"),
            p("checked", True, "fall", None),
            p("unresolvable", None, None, "grow"),
            p("open", None, None, "grow"),
        ]
    )
    assert (s["open"], s["checked"], s["unresolvable"]) == (1, 3, 1)
    assert s["hit_rate"] == pytest.approx(2 / 3)
    assert (s["method_checked"], s["method_correct"]) == (2, 2) and s["method_hit_rate"] == 1.0
    empty = summary([])
    assert empty["hit_rate"] is None and empty["method_hit_rate"] is None
