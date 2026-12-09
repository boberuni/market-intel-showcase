"""The shapes of the API's JSON answers.

How it works
------------
Each class is a `pydantic` model. FastAPI uses them twice: to check every answer before it is
sent (a missing or mistyped field is caught on our side, not in the browser), and to publish the
contract as an OpenAPI document at ``/api/openapi.json``. The dashboard's TypeScript types are
written against that document.

Conventions: every time is Unix seconds in UTC, and a value that could not be computed is
``null``. ``null`` never means zero.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

Evidence = Literal["observed", "derived", "inferred", "hypothesis", "opinion"]


class GameRef(BaseModel):
    game_id: int
    place_id: int | None
    name: str | None
    genre: str | None
    tier: str


class ExplanationLine(BaseModel):
    text: str
    evidence: Evidence


class ScoreRun(BaseModel):
    score_run_id: int
    method_version: str
    computed_at: int
    anchor_day: int  # windows end at this midnight (UTC)
    games_tracked: int
    games_with_series: int
    games_scored: int
    index_days: int


class CategorySummary(BaseModel):
    key: str
    title: str
    rule: str
    eligible: int
    listed: int


class Meta(BaseModel):
    mode: Literal["demo", "live"]
    source: str
    is_demo: bool
    data_as_of: int
    games_tracked: int
    score_run: ScoreRun | None
    categories: list[CategorySummary]
    attribution: str
    limitations: list[str]


class Member(BaseModel):
    rank: int
    score: float
    game: GameRef
    basis: Literal["hour", "day"]
    confidence: Literal["high", "medium", "low"]
    labels: list[str]
    recent_mean: float | None
    growth: float | None
    growth_relative: float | None
    slope14: float | None
    early_signal: float | None
    matched_share: float | None
    spark: list[float | None]  # one value per day, oldest first; null = no valid day
    explanation: list[ExplanationLine]


class Category(CategorySummary):
    tracked: int
    members: list[Member]


class IndexPoint(BaseModel):
    day: int
    index_value: float
    link: float | None
    segment: int
    panel_games: int


class Overview(BaseModel):
    meta: Meta
    categories: list[Category]
    market_index: list[IndexPoint]


class SeriesPoint(BaseModel):
    t: int
    players: float
    peak: int | None = None
    low: int | None = None


class Series(BaseModel):
    game_id: int
    resolution: Literal["hour", "day"]
    basis: Literal["hour", "day"]  # for daily points: rolled up from hours, or the provider's own
    source: str
    start: int
    end: int
    points: list[SeriesPoint]  # missing buckets are absent, never zero


class Stats(BaseModel):
    as_of: int | None
    players_now: int | None
    visits: int | None
    favourites: int | None
    likes_percent: float | None
    all_time_peak: int | None
    all_time_peak_on: int | None


class Score(BaseModel):
    basis: Literal["hour", "day"]
    valid_days: int
    confidence: Literal["high", "medium", "low"]
    labels: list[str]
    components: dict[str, Any]


class Membership(BaseModel):
    category: str
    title: str
    rank: int
    listed: int
    score: float
    explanation: list[ExplanationLine]


class WatchInfo(BaseModel):
    added_at: int
    note: str | None


class CountTrust(BaseModel):
    """Is the player count believable? The method's signs (a hypothesis) and the owner's mark."""

    flagged: bool  # the method's own view: the count looks unusual
    signs: list[str]  # flat_day, long_sessions, few_favourites, few_votes
    reasons: list[str]  # one plain sentence per sign
    swing_ratio: float | None  # quietest hour / busiest hour on the typical full day
    swing_days: int
    session_minutes: float | None
    mark: Literal["distrust", "trust"] | None  # the owner's word; it wins over the flag
    note: str
    marked_at: int | None
    set_aside: bool  # left out of the trusted tag totals


class CountMarkRequest(BaseModel):
    mark: Literal["distrust", "trust"] | None  # null withdraws the mark
    note: str = ""


class GameDetail(BaseModel):
    game: GameRef
    universe_id: int | None
    creator_name: str | None
    creator_type: str | None
    created_on_roblox: int | None
    updated_on_roblox: int | None
    first_discovered_at: int
    first_discovered_via: str
    tier_reason: str | None
    stats: Stats
    score: Score | None
    count: CountTrust
    memberships: list[Membership]
    watch: WatchInfo | None
    planted_pattern: str | None  # demo data only: the pattern the generator planted
    tags: list[GameTag]
    notes: list[PlayNote]
    predictions: list[Prediction]


class GameRow(BaseModel):
    game: GameRef
    recent_mean: float | None
    growth: float | None
    slope14: float | None
    momentum: float | None
    confidence: Literal["high", "medium", "low"] | None
    labels: list[str]
    categories: list[str]
    watched: bool


class GamesPage(BaseModel):
    total: int
    items: list[GameRow]


class CompareGame(BaseModel):
    game: GameRef
    basis: Literal["hour", "day"]
    values: list[float | None]  # aligned with CompareOut.days
    recent_mean: float | None
    growth: float | None
    slope14: float | None
    labels: list[str]


class Compare(BaseModel):
    days: list[int]
    games: list[CompareGame]


class WatchItem(BaseModel):
    row: GameRow
    added_at: int
    note: str | None


class WatchRequest(BaseModel):
    note: str | None = None


class JobHealth(BaseModel):
    job: str
    last_status: str | None
    last_started: int | None
    last_success: int | None
    overdue: bool


class Health(BaseModel):
    mode: str | None
    schema_version: int
    source: str
    now: int
    jobs: list[JobHealth]
    budget_used: int
    budget_reserved: int
    budget_ceiling: int
    budget_provider_used: int | None
    errors_24h: dict[str, int]
    fetches_24h: int
    tiers: dict[str, int]
    hot_hours_7d: dict[str, int]
    stale_coverage: int
    permanent_gaps: int
    chart_hours_missing_24h: int
    lease: str | None
    last_backup: str | None
    last_backup_verified: bool | None
    games_total: int
    series_rows: int
    problems: list[str]


# ----------------------------------------------------------------------------- Phase 3: gameplay


class TaxonomyTerm(BaseModel):
    term: str
    label: str
    description: str
    facet: str


class TaxonomyFacet(BaseModel):
    key: str
    title: str
    terms: list[TaxonomyTerm]


class Taxonomy(BaseModel):
    version: str
    facets: list[TaxonomyFacet]


class TagSource(BaseModel):
    origin: Literal["vendor", "keyword", "play_note", "ai"]
    evidence: Evidence
    confidence: Literal["low", "medium", "high"]
    reason: str


class GameTag(BaseModel):
    term: str
    label: str
    facet: str
    facet_title: str
    status: Literal["applied", "proposed", "rejected"]
    decision: Literal["accepted", "rejected"] | None  # the owner's verdict, if any
    evidence: Evidence
    sources: list[TagSource]


class TagDecisionRequest(BaseModel):
    decision: Literal["accepted", "rejected"] | None  # null withdraws the verdict


class TagDemand(BaseModel):
    term: str
    label: str
    facet: str
    facet_title: str
    games: int
    scored: int
    players: float | None
    players_share: float | None
    growth: float | None
    growth_relative: float | None
    growing_share: float | None
    new_entrants: int
    top3_share: float | None
    hhi: float | None
    median_likes: float | None
    median_update_age_days: float | None
    # The same tag without the games whose player count is not trusted. The defaults keep
    # evidence saved before these fields existed readable.
    set_aside_games: int = 0
    players_trusted: float | None = None
    growth_trusted: float | None = None


class TagDemandPoint(BaseModel):
    computed_at: int
    games: int
    players: float | None
    growth: float | None


class TagDetail(BaseModel):
    term: str
    label: str
    description: str
    facet_title: str
    min_games: int  # a tag with fewer tracked games has no demand row
    demand: TagDemand | None
    history: list[TagDemandPoint]
    games: list[GameRow]


class TagProposal(BaseModel):
    game: GameRef
    term: str
    label: str
    confidence: Literal["low", "medium", "high"]
    reason: str
    suggested_at: int


class PlayNote(BaseModel):
    session_id: int
    game_id: int
    played_at: int
    minutes: int | None
    rating: int | None
    notes: str
    created_at: int


class PlayNoteRequest(BaseModel):
    notes: str
    minutes: int | None = None
    rating: int | None = None
    played_at: int | None = None
    tags: list[str] = []


class Prediction(BaseModel):
    prediction_id: int
    game_id: int
    game_name: str | None
    made_at: int
    horizon_days: int
    baseline_day: int
    due_day: int
    expect: Literal["grow", "hold", "fall"]
    reasoning: str
    baseline_players: float
    status: Literal["open", "checked", "unresolvable"]
    checked_at: int | None
    outcome_players: float | None
    outcome_ratio: float | None
    actual: Literal["grow", "hold", "fall"] | None
    correct: bool | None
    lesson: str | None
    # What the method said when the call was made (its momentum score, read as a call).
    method_momentum: float | None
    method_categories: list[str]
    method_call: Literal["grow", "hold", "fall"] | None


class PredictionRequest(BaseModel):
    game_id: int
    expect: Literal["grow", "hold", "fall"]
    horizon_days: int
    reasoning: str


class LessonRequest(BaseModel):
    lesson: str | None


class JournalSummary(BaseModel):
    open: int
    checked: int
    unresolvable: int
    correct: int
    hit_rate: float | None
    method_checked: int
    method_correct: int
    method_hit_rate: float | None


class Journal(BaseModel):
    horizons: list[int]
    grow_ratio: float
    fall_ratio: float
    summary: JournalSummary
    predictions: list[Prediction]


# --------------------------------------------------------------------------- ideas (Phase 4)

Verdict = Literal["pursue", "park", "drop"]


class IdeaTag(BaseModel):
    term: str
    label: str
    facet_title: str


class Idea(BaseModel):
    idea_id: int
    title: str
    pitch: str
    notes: str | None
    status: Literal["exploring", "pursue", "park", "drop"]  # the newest verdict, if any
    status_at: int | None
    tags: list[IdeaTag]
    references: int
    reports: int
    created_at: int
    updated_at: int


class IdeaRequest(BaseModel):
    title: str
    pitch: str
    notes: str | None = None
    tags: list[str] = []


class IdeaReferenceRequest(BaseModel):
    note: str | None = None


class IdeaReportRequest(BaseModel):
    verdict: Verdict | None = None  # null saves the evidence without a decision
    reasoning: str | None = None


class IdeaSharedTag(BaseModel):
    term: str
    label: str
    evidence: Evidence  # where the tag on that game came from


class IdeaGame(BaseModel):
    game: GameRef
    shared: list[IdeaSharedTag]
    players: float | None
    # "recent_mean": the scored three-day mean. "latest": one reading, because there is no score.
    players_basis: Literal["recent_mean", "latest"] | None
    growth: float | None
    slope14: float | None
    momentum: float | None
    confidence: Literal["high", "medium", "low"] | None
    labels: list[str]
    categories: list[str]
    note: str | None  # the owner's note on a reference game


class IdeaTagEvidence(IdeaTag):
    games: int  # tracked games carrying the tag
    players: float | None
    demand: TagDemand | None  # null when the tag has too few games or there is no score run


class IdeaLadderStep(BaseModel):
    at_least: int  # games sharing at least this many of the idea's tags
    games: int
    players: float | None


class IdeaNote(BaseModel):
    game: GameRef
    played_at: int
    rating: int | None
    minutes: int | None
    notes: str


class IdeaPrediction(BaseModel):
    game: GameRef
    made_at: int
    expect: Literal["grow", "hold", "fall"]
    horizon_days: int
    status: Literal["open", "checked", "unresolvable"]
    actual: Literal["grow", "hold", "fall"] | None
    correct: bool | None


class IdeaContext(BaseModel):
    source: str
    mode: str
    data_as_of: int
    score_run: ScoreRun | None
    taxonomy_version: str
    games_tracked: int
    attribution: str
    limitations: list[str]


class IdeaEvidence(BaseModel):
    context: IdeaContext
    tags: list[IdeaTagEvidence]
    ladder: list[IdeaLadderStep]
    comparables: list[IdeaGame]
    references: list[IdeaGame]
    notes: list[IdeaNote]
    predictions: list[IdeaPrediction]
    gaps: list[str]  # what the evidence could not establish, in plain words


class IdeaReport(BaseModel):
    report_id: int
    created_at: int
    verdict: Verdict | None
    reasoning: str | None
    method_version: str | None
    score_run_id: int | None


class IdeaDetail(BaseModel):
    idea: Idea
    evidence: IdeaEvidence
    reports: list[IdeaReport]


class Created(BaseModel):
    id: int


GameDetail.model_rebuild()
