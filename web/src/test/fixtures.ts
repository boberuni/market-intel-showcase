/**
 * Hand-made API answers for tests. They are typed with the generated contract types, so a
 * fixture that no longer matches the API fails the type check.
 */
import type {
  Category,
  GameDetail,
  Health,
  Idea,
  IdeaDetail,
  IdeaGame,
  Journal,
  Member,
  Meta,
  Overview,
  Prediction,
  TagDemand,
  Taxonomy,
} from '../api/types'

const DAY = 86_400
export const ANCHOR = 1_796_256_000 // 3 Dec 2026, 00:00 UTC

export const meta: Meta = {
  mode: 'demo',
  source: 'synthetic',
  is_demo: true,
  data_as_of: ANCHOR + DAY + 7800,
  games_tracked: 600,
  score_run: {
    score_run_id: 4,
    method_version: '2026.12-1',
    computed_at: ANCHOR + DAY + 7800,
    anchor_day: ANCHOR,
    games_tracked: 600,
    games_with_series: 565,
    games_scored: 500,
    index_days: 14,
  },
  categories: [
    { key: 'rapid_breakout', title: 'Rapid breakouts', rule: 'Damped growth G of at least 0.69.', eligible: 494, listed: 2 },
    { key: 'declining', title: 'Declining', rule: 'Trend of 2 % a day or more downward.', eligible: 529, listed: 0 },
  ],
  attribution: 'Synthetic demo data. Every game here is fictional.',
  limitations: ['Rankings cover tracked games only.'],
}

export function member(over: Partial<Member> = {}): Member {
  return {
    rank: 1,
    score: 1.64,
    game: { game_id: 404, place_id: 9100000227, name: 'Frosty Taco Tower Defense', genre: 'Strategy', tier: 'hot' },
    basis: 'hour',
    confidence: 'high',
    labels: [],
    recent_mean: 5531.4,
    growth: 1.64,
    growth_relative: 1.47,
    slope14: 0.14,
    early_signal: null,
    matched_share: 0.986,
    spark: [947, 968, 1075, null, 981, 987, 1024, 1120, 1319, 2049, 3184, 4071, 5587, 6875],
    explanation: [
      { text: 'The last 3 complete days averaged 5,531 players, against 997 a week earlier.', evidence: 'derived' },
      { text: 'Listed under Rapid breakouts. It is our claim, not a forecast.', evidence: 'hypothesis' },
    ],
    ...over,
  }
}

export const breakouts: Category = {
  key: 'rapid_breakout',
  title: 'Rapid breakouts',
  rule: 'Damped growth G of at least 0.69.',
  eligible: 494,
  listed: 2,
  tracked: 600,
  members: [
    member(),
    member({
      rank: 2,
      score: 0.81,
      game: { game_id: 7, place_id: 9100000007, name: 'Pixel Panda <b>Racing</b>', genre: null, tier: 'warm' },
      basis: 'day',
      confidence: 'low',
      labels: ['unconfirmed', 'lower_resolution'],
      recent_mean: 640,
      growth: 0.81,
      growth_relative: null, // unknown: must be shown as a dash, never as 0
      slope14: null,
      explanation: [{ text: 'Daily data only (lower resolution).', evidence: 'observed' }],
    }),
  ],
}

export const declining: Category = { ...breakouts, key: 'declining', title: 'Declining', listed: 0, eligible: 529, members: [] }

export const overview: Overview = {
  meta,
  categories: [{ ...breakouts, members: breakouts.members }, declining],
  market_index: Array.from({ length: 9 }, (_, i) => ({
    day: ANCHOR - (8 - i) * DAY,
    index_value: 100 + i * 2,
    link: i === 0 ? null : 1.02,
    segment: 1,
    panel_games: i === 0 ? 0 : 560,
  })),
}

export const health: Health = {
  mode: 'demo',
  schema_version: 2,
  source: 'synthetic',
  now: ANCHOR + DAY,
  jobs: [{ job: 'charts', last_status: 'ok', last_started: ANCHOR, last_success: ANCHOR, overdue: false }],
  budget_used: 19,
  budget_reserved: 0,
  budget_ceiling: 800,
  budget_provider_used: 19,
  errors_24h: {},
  fetches_24h: 296,
  tiers: { hot: 120, warm: 400, cold: 80 },
  hot_hours_7d: { '151+ (>=90%)': 113 },
  stale_coverage: 0,
  permanent_gaps: 0,
  chart_hours_missing_24h: 1,
  lease: null,
  last_backup: null,
  last_backup_verified: null,
  games_total: 600,
  series_rows: 192420,
  problems: ['no backup yet (run `mi backup create`)'],
}

export const game: GameDetail = {
  game: { game_id: 404, place_id: 9100000227, name: 'Frosty Taco Tower Defense', genre: 'Strategy', tier: 'hot' },
  universe_id: 8100000227,
  creator_name: 'DragonCosmicStudio',
  creator_type: 'User',
  created_on_roblox: ANCHOR - 800 * DAY,
  updated_on_roblox: ANCHOR - 12 * DAY,
  first_discovered_at: ANCHOR - 13 * DAY,
  first_discovered_via: 'list:rising:day:rising',
  tier_reason: 'early signal',
  stats: {
    as_of: ANCHOR,
    players_now: 6012,
    visits: 4218330,
    favourites: 12480,
    likes_percent: 87,
    all_time_peak: 7900,
    all_time_peak_on: ANCHOR,
  },
  score: {
    basis: 'hour',
    valid_days: 35,
    confidence: 'high',
    labels: [],
    components: {
      recent_mean: 5531.4,
      baseline_mean: 997.2,
      growth: 1.64,
      growth_relative: 1.47,
      slope14: 0.14,
      up_days: 12,
      day_changes: 13,
      matched_pairs: 71,
      matched_possible: 72,
      matched_share: 0.986,
      acceleration: 0.3,
      held_days: 6,
      spike: false,
      update_bump: false,
      session_minutes: null,
    },
  },
  count: {
    flagged: false,
    signs: [],
    reasons: [],
    swing_ratio: 0.46,
    swing_days: 7,
    session_minutes: null,
    mark: null,
    note: '',
    marked_at: null,
    set_aside: false,
  },
  memberships: [
    {
      category: 'rapid_breakout',
      title: 'Rapid breakouts',
      rank: 2,
      listed: 14,
      score: 1.64,
      explanation: [{ text: 'Damped growth G = +1.64.', evidence: 'derived' }],
    },
  ],
  watch: null,
  planted_pattern: 'breakout',
  tags: [
    {
      term: 'loop_tower_defense',
      label: 'Tower defense',
      facet: 'core_loop',
      facet_title: 'Core loop',
      status: 'applied',
      decision: null,
      evidence: 'hypothesis',
      sources: [{ origin: 'keyword', evidence: 'hypothesis', confidence: 'low', reason: "the name contains 'tower defense'" }],
    },
    {
      term: 'rep_events',
      label: 'Timed events',
      facet: 'replayability',
      facet_title: 'Replayability',
      status: 'proposed',
      decision: null,
      evidence: 'opinion',
      sources: [{ origin: 'ai', evidence: 'opinion', confidence: 'low', reason: 'A guess from the <b>trend</b>.' }],
    },
    {
      term: 'theme_food',
      label: 'Food',
      facet: 'theme',
      facet_title: 'Theme',
      status: 'rejected',
      decision: 'rejected',
      evidence: 'hypothesis',
      sources: [{ origin: 'keyword', evidence: 'hypothesis', confidence: 'low', reason: "the name contains 'taco'" }],
    },
  ],
  notes: [
    { session_id: 3, game_id: 404, played_at: ANCHOR - DAY, minutes: 25, rating: 4, notes: 'Fast first minute.', created_at: ANCHOR },
  ],
  predictions: [],
}

export const taxonomy: Taxonomy = {
  version: '2026.12-1',
  facets: [
    {
      key: 'core_loop',
      title: 'Core loop',
      terms: [
        { term: 'loop_tower_defense', label: 'Tower defense', description: 'Place units along a path.', facet: 'core_loop' },
        { term: 'loop_tycoon', label: 'Tycoon', description: 'Earn, buy, grow.', facet: 'core_loop' },
      ],
    },
    {
      key: 'audience',
      title: 'Audience',
      terms: [{ term: 'aud_young', label: 'Young children', description: 'Works for under-10s.', facet: 'audience' }],
    },
  ],
}

export function tagDemand(over: Partial<TagDemand> = {}): TagDemand {
  return {
    term: 'loop_tycoon',
    label: 'Tycoon',
    facet: 'core_loop',
    facet_title: 'Core loop',
    games: 54,
    scored: 41,
    players: 292660,
    players_share: 0.12,
    growth: 0.32,
    growth_relative: 0.14,
    growing_share: 0.41,
    new_entrants: 4,
    top3_share: 0.64,
    hhi: 0.21,
    median_likes: 81,
    median_update_age_days: 9,
    set_aside_games: 0,
    players_trusted: 292660,
    growth_trusted: 0.32,
    ...over,
  }
}

export function prediction(over: Partial<Prediction> = {}): Prediction {
  return {
    prediction_id: 1,
    game_id: 404,
    game_name: 'Frosty Taco Tower Defense',
    made_at: ANCHOR,
    horizon_days: 14,
    baseline_day: ANCHOR,
    due_day: ANCHOR + 14 * DAY,
    expect: 'grow',
    reasoning: 'Still accelerating.',
    baseline_players: 5531,
    status: 'open',
    checked_at: null,
    outcome_players: null,
    outcome_ratio: null,
    actual: null,
    correct: null,
    lesson: null,
    method_momentum: 1.35,
    method_categories: ['rapid_breakout'],
    method_call: 'grow',
    ...over,
  }
}

export const journal: Journal = {
  horizons: [7, 14, 28],
  grow_ratio: 1.2,
  fall_ratio: 0.8,
  summary: { open: 1, checked: 2, unresolvable: 1, correct: 1, hit_rate: 0.5, method_checked: 2, method_correct: 2, method_hit_rate: 1 },
  predictions: [
    prediction(),
    prediction({ prediction_id: 2, status: 'checked', expect: 'grow', actual: 'hold', correct: false, outcome_players: 5700, outcome_ratio: 1.03, method_call: 'hold', lesson: 'Jumps fade.' }),
    prediction({ prediction_id: 3, status: 'checked', expect: 'fall', actual: 'fall', correct: true, outcome_players: 3000, outcome_ratio: 0.54, method_call: 'fall' }),
    prediction({ prediction_id: 4, status: 'unresolvable', method_call: null, method_momentum: null }),
  ],
}

export const idea: Idea = {
  idea_id: 1,
  title: 'Dino Park Tycoon',
  pitch: 'Build a park and catch the dinos that break out.',
  notes: null,
  status: 'exploring',
  status_at: null,
  tags: [
    { term: 'loop_tycoon', label: 'Tycoon', facet_title: 'Core loop' },
    { term: 'loop_tower_defense', label: 'Tower defense', facet_title: 'Core loop' },
  ],
  references: 0,
  reports: 0,
  created_at: ANCHOR,
  updated_at: ANCHOR,
}

export function ideaGame(over: Partial<IdeaGame> = {}): IdeaGame {
  return {
    game: { game_id: 404, place_id: 9404, name: 'Lava Llama Tycoon', genre: 'Tycoon', tier: 'hot' },
    shared: [{ term: 'loop_tycoon', label: 'Tycoon', evidence: 'observed' }],
    players: 12_000,
    players_basis: 'recent_mean',
    growth: Math.log(1.5),
    slope14: 0.03,
    momentum: 0.4,
    confidence: 'high',
    labels: [],
    categories: ['rapid_breakout'],
    note: null,
    ...over,
  }
}

export const ideaDetail: IdeaDetail = {
  idea,
  evidence: {
    context: {
      source: 'synthetic',
      mode: 'demo',
      data_as_of: ANCHOR + DAY + 7800,
      score_run: meta.score_run,
      taxonomy_version: '2026.12-1',
      games_tracked: 600,
      attribution: 'Synthetic demo data. Every game here is fictional.',
      limitations: [],
    },
    tags: [
      { term: 'loop_tycoon', label: 'Tycoon', facet_title: 'Core loop', games: 54, players: 293_000, demand: tagDemand() },
      { term: 'loop_tower_defense', label: 'Tower defense', facet_title: 'Core loop', games: 2, players: null, demand: null },
    ],
    ladder: [
      { at_least: 2, games: 0, players: null },
      { at_least: 1, games: 56, players: 293_000 },
    ],
    comparables: [
      ideaGame(),
      ideaGame({
        game: { game_id: 7, place_id: 9007, name: 'Wobbly <b>Tower</b> Defenders', genre: null, tier: 'cold' },
        shared: [{ term: 'loop_tower_defense', label: 'Tower defense', evidence: 'hypothesis' }],
        players: 310,
        players_basis: 'latest',
        growth: null,
        slope14: null,
        momentum: null,
        confidence: null,
        categories: [],
      }),
    ],
    references: [],
    notes: [],
    predictions: [],
    gaps: [
      "Only 2 tracked games carry 'Tower defense' (a tag needs 5 games), so there is no demand figure for it.",
      'No tracked game carries all 2 tags. That can mean an open niche, or that tags are too sparse to tell. By itself it is not evidence of demand.',
    ],
  },
  reports: [],
}

/** Answer `fetch` from a table of path -> body. Unknown paths answer 404 like the real API. */
export function fakeFetch(routes: Record<string, unknown>) {
  return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === 'string' ? input : input.toString()
    const path = url.split('?')[0]
    if (init?.method === 'POST') return Response.json({ id: 1 }, { status: 201 })
    if (init?.method && init.method !== 'GET') return new Response(null, { status: 204 })
    if (path in routes) return Response.json(routes[path])
    return Response.json({ detail: `no such endpoint: ${path}` }, { status: 404, statusText: 'Not Found' })
  }
}
