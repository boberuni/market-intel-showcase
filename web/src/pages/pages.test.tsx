import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRoutes } from '../App'
import type { LineChartProps } from '../components/LineChartImpl'
import {
  breakouts,
  declining,
  fakeFetch,
  game,
  health,
  idea,
  ideaDetail,
  ideaGame,
  journal,
  meta,
  overview,
  tagDemand,
  taxonomy,
} from '../test/fixtures'

// The real chart needs a canvas, which the test browser does not have. A stand-in records what
// the page asked the chart to draw.
vi.mock('../components/LineChart', () => ({
  LineChart: (props: LineChartProps) => (
    <div data-testid="chart" data-series={JSON.stringify(props.series)} data-bands={JSON.stringify(props.bands ?? [])}>
      {props.ariaLabel}
    </div>
  ),
}))

const ROUTES: Record<string, unknown> = {
  '/api/meta': meta,
  '/api/overview': overview,
  '/api/health': health,
  '/api/categories/rapid_breakout': breakouts,
  '/api/categories/declining': declining,
  '/api/games/404': game,
  '/api/games/404/series': {
    game_id: 404,
    resolution: 'day',
    basis: 'hour',
    source: 'synthetic',
    start: 0,
    end: 4 * 86_400,
    points: [
      { t: 0, players: 900 },
      { t: 86_400, players: 950 },
      { t: 3 * 86_400, players: 2000 }, // day 2 has no valid reading
    ],
  },
  '/api/watchlist': [],
  '/api/taxonomy': taxonomy,
  '/api/tags': [
    tagDemand(),
    tagDemand({ term: 'loop_obby', label: 'Obby', games: 6, scored: 2, players: 900, growth: null, growing_share: null, top3_share: 0.9 }),
    tagDemand({ term: 'loop_rng', label: 'RNG rolling', players: 5000, growth: 0.9, new_entrants: 9 }),
  ],
  '/api/tags/loop_tycoon': {
    term: 'loop_tycoon',
    label: 'Tycoon',
    description: 'Earn, buy, grow.',
    facet_title: 'Core loop',
    min_games: 5,
    demand: tagDemand(),
    history: [],
    games: [],
  },
  '/api/tags/aud_young': {
    term: 'aud_young',
    label: 'Young children',
    description: 'Works for under-10s.',
    facet_title: 'Audience',
    min_games: 5,
    demand: null,
    history: [],
    games: [],
  },
  '/api/tag-proposals': [
    {
      game: game.game,
      term: 'rep_events',
      label: 'Timed events',
      confidence: 'low',
      reason: 'A guess from the <b>trend</b>.',
      suggested_at: 0,
    },
  ],
  '/api/journal': journal,
}

/** The requests the page made that change something (everything except GET). */
function writes(): { url: string; method: string; body: unknown }[] {
  return vi
    .mocked(fetch)
    .mock.calls.filter(([, init]) => init?.method && init.method !== 'GET')
    .map(([url, init]) => ({
      url: String(url),
      method: String(init?.method),
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined,
    }))
}

function open(path: string, routes = ROUTES) {
  vi.stubGlobal('fetch', vi.fn(fakeFetch(routes)))
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
    </MemoryRouter>,
  )
}

beforeEach(() => window.localStorage.clear())

describe('the frame', () => {
  it('keeps a DEMO banner on screen while the data is synthetic', async () => {
    open('/')
    expect(await screen.findByText('DEMO')).toBeInTheDocument()
    expect(screen.getByText('Synthetic demo data. Every game here is fictional.')).toBeInTheDocument()
    expect(screen.getByText(/Data as of 4 Dec 2026, 02:10 UTC/)).toBeInTheDocument()
  })

  it('shows no DEMO banner for live data, but still names the source', async () => {
    const live = { ...meta, mode: 'live', is_demo: false, source: 'ccucheck', attribution: 'Player-count data from CCUCheck.' }
    open('/categories', { ...ROUTES, '/api/meta': live })
    expect(await screen.findByText('Player-count data from CCUCheck.')).toBeInTheDocument()
    expect(screen.queryByText('DEMO')).toBeNull()
  })

  it('explains an API failure and an unknown address', async () => {
    open('/', {})
    expect(await screen.findByRole('alert')).toHaveTextContent('no such endpoint: /api/meta')
    open('/nowhere')
    expect(await screen.findByText('Page not found')).toBeInTheDocument()
  })
})

describe('Overview', () => {
  it('shows the counts, the index change and the top of each category', async () => {
    open('/')
    expect(await screen.findByText('565 have a player-count series')).toBeInTheDocument()
    expect(screen.getByText('+14 %')).toBeInTheDocument() // index 102 -> 116 over the last 7 days
    expect(await screen.findByText('400 more at daily resolution')).toBeInTheDocument()
    expect(screen.getByText('2 listed of 494 eligible')).toBeInTheDocument()
    expect(screen.getByText('No game qualifies right now.')).toBeInTheDocument() // the empty category says so
    expect(await screen.findByTestId('chart')).toHaveTextContent('Market index by day')
  })
})

describe('a category list', () => {
  it('ranks the games and opens the first row to show why it is listed', async () => {
    open('/categories/rapid_breakout')
    const table = await screen.findByRole('table')
    const rows = within(table).getAllByRole('row')
    expect(within(rows[1]).getByText('Frosty Taco Tower Defense')).toBeInTheDocument()
    expect(within(rows[1]).getByText('5,531')).toBeInTheDocument()
    expect(within(rows[1]).getByText('+1.64')).toBeInTheDocument()
    expect(screen.getByText('The last 3 complete days averaged 5,531 players, against 997 a week earlier.')).toBeInTheDocument()
    expect(screen.getByText('Listed under Rapid breakouts. It is our claim, not a forecast.')).toBeInTheDocument()
    expect(screen.getByText(/2 listed of 494 eligible, 600 tracked\. Windows end on 2 Dec 2026\./)).toBeInTheDocument()
  })

  it('shows unknown values as a dash, flags in words, and names as plain text', async () => {
    open('/categories/rapid_breakout')
    const row = (await screen.findByText('Pixel Panda <b>Racing</b>')).closest('tr')!
    expect(within(row).getAllByText('–')).toHaveLength(2) // vs market and trend are unknown, not 0
    expect(within(row).queryByText('0')).toBeNull()
    expect(within(row).getByText('unconfirmed')).toBeInTheDocument()
    expect(within(row).getByText('daily data')).toBeInTheDocument()
    expect(within(row).getByText('low')).toBeInTheDocument()
    expect(within(row).getByText('Genre unknown')).toBeInTheDocument()
  })

  it('opens and closes a row, and offers the exports', async () => {
    const user = userEvent.setup()
    open('/categories/rapid_breakout')
    await user.click(await screen.findByRole('button', { name: 'Show why' }))
    expect(screen.getByText('Daily data only (lower resolution).')).toBeInTheDocument()
    await user.click(screen.getAllByRole('button', { name: 'Hide why' })[0])
    expect(screen.queryByText('Listed under Rapid breakouts. It is our claim, not a forecast.')).toBeNull()
    expect(screen.getByRole('link', { name: 'Export CSV' })).toHaveAttribute('href', '/api/export/categories/rapid_breakout.csv')
    expect(screen.getByRole('link', { name: 'Export Markdown' })).toHaveAttribute('href', '/api/export/categories/rapid_breakout.md')
  })

  it('says so when no game meets the rule', async () => {
    open('/categories/declining')
    expect(await screen.findByText(/No tracked game meets this rule right now\. 529 had enough data/)).toBeInTheDocument()
  })

  it('adds a game to the compare list from its row', async () => {
    const user = userEvent.setup()
    open('/categories/rapid_breakout')
    await user.click(await screen.findByRole('button', { name: 'Add to compare' }))
    expect(screen.getByRole('link', { name: 'In compare list' })).toBeInTheDocument()
    expect(JSON.parse(window.localStorage.getItem('mi.compare') ?? '[]')[0]).toBe(404)
  })
})

describe('a game page', () => {
  it('shows the headline numbers with what they are compared against', async () => {
    open('/games/404')
    expect(await screen.findByRole('heading', { name: 'Frosty Taco Tower Defense' })).toBeInTheDocument()
    expect(screen.getByText('997 on the same weekdays a week earlier')).toBeInTheDocument()
    expect(screen.getByText('plain change +455 %, vs market +1.47')).toBeInTheDocument()
    expect(screen.getByText('up on 12 of 13 days')).toBeInTheDocument()
    expect(screen.getByText('71 of 72 hours matched, 35 valid days')).toBeInTheDocument()
    expect(screen.getByText('rank 2 of 14')).toBeInTheDocument()
    expect(screen.getByText('breakout')).toBeInTheDocument() // planted pattern, demo only
  })

  it('draws a gap for the missing day and shades the two growth windows', async () => {
    open('/games/404')
    const chart = await screen.findByTestId('chart')
    const series = JSON.parse(chart.getAttribute('data-series') ?? '[]')
    expect(series[0].points).toEqual([
      [0, 900],
      [86_400_000, 950],
      [2 * 86_400_000, null], // the gap: never 0, never a straight line across
      [3 * 86_400_000, 2000],
    ])
    const bands = JSON.parse(chart.getAttribute('data-bands') ?? '[]')
    expect(bands.map((b: { label: string }) => b.label)).toEqual(['Baseline (B)', 'Recent (R)'])
    expect(bands[1].to - bands[1].from).toBe(3 * 86_400_000)
    expect(bands[1].from - bands[0].from).toBe(7 * 86_400_000) // exactly one week apart
  })

  it('watches a game with one click', async () => {
    const user = userEvent.setup()
    open('/games/404')
    await user.click(await screen.findByRole('button', { name: 'Watch' }))
    const calls = vi.mocked(fetch).mock.calls
    expect(calls.some(([url, init]) => url === '/api/watchlist/404' && init?.method === 'PUT')).toBe(true)
  })

  it('explains a game that has no scores instead of showing empty numbers', async () => {
    open('/games/404', { ...ROUTES, '/api/games/404': { ...game, score: null, memberships: [] } })
    expect(await screen.findByText(/This game has no scores/)).toBeInTheDocument()
    expect(screen.getByText(/It does not mean it is doing badly/)).toBeInTheDocument()
  })
})

describe('Health', () => {
  it('lists what needs attention and the request budget', async () => {
    open('/health')
    expect(await screen.findByText('1 thing needs attention')).toBeInTheDocument()
    expect(screen.getByText('no backup yet (run `mi backup create`)')).toBeInTheDocument()
    expect(screen.getByRole('meter', { name: 'Requests used today' })).toHaveAttribute('aria-valuenow', '19')
    expect(screen.getByText('120 hourly, 400 daily, 80 lists only')).toBeInTheDocument()
  })
})

describe('Tags', () => {
  it('lists demand per tag as a hypothesis, with unknown growth as a dash', async () => {
    open('/tags')
    const obby = (await screen.findByRole('link', { name: 'Obby' })).closest('tr')!
    expect(within(obby).getAllByText('–')).toHaveLength(2) // growth and growing share: too few scored games
    expect(within(obby).getByText('(2 scored)')).toBeInTheDocument()
    const tycoon = screen.getByRole('link', { name: 'Tycoon' }).closest('tr')!
    expect(within(tycoon).getByText('+38 %')).toBeInTheDocument() // ln growth 0.32 as a percentage
    expect(within(tycoon).getByText('64 %')).toBeInTheDocument()
    expect(screen.getByText(/weak evidence/)).toBeInTheDocument()
  })

  it('shows a tag both ways when some of its games were set aside', async () => {
    const padded = tagDemand({ set_aside_games: 1, players_trusted: 42660, growth_trusted: 0.1 })
    open('/tags', { ...ROUTES, '/api/tags': [padded] })
    const row = (await screen.findByRole('link', { name: 'Tycoon' })).closest('tr')!
    expect(within(row).getByText(/292,660/)).toBeInTheDocument() // every game, as before
    expect(within(row).getByText('42,660 without 1 set aside')).toBeInTheDocument()
    expect(within(row).getByText('+11 % without')).toBeInTheDocument()
  })

  it('sorts by the chosen column and keeps unknown values last', async () => {
    const user = userEvent.setup()
    open('/tags')
    const names = () => screen.getAllByRole('row').slice(1).map((row) => within(row).getAllByRole('link')[0].textContent)
    await screen.findByRole('link', { name: 'Obby' })
    expect(names()).toEqual(['Tycoon', 'RNG rolling', 'Obby']) // by players
    await user.click(screen.getByRole('button', { name: 'Growth' }))
    expect(names()).toEqual(['RNG rolling', 'Tycoon', 'Obby']) // Obby has no growth: last, not "lowest"
    await user.click(screen.getByRole('button', { name: 'New' }))
    expect(names()[0]).toBe('RNG rolling')
  })

  it('shows AI suggestions as waiting, as plain text, and sends the decision', async () => {
    const user = userEvent.setup()
    open('/tags')
    expect(await screen.findByText('1 AI suggestion waiting for you')).toBeInTheDocument()
    expect(screen.getByText(/low confidence: A guess from the <b>trend<\/b>\./)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Accept' }))
    expect(writes()).toEqual([{ url: '/api/games/404/tags/rep_events', method: 'PUT', body: { decision: 'accepted' } }])
  })

  it('shows one tag with its numbers, or says why there are none', async () => {
    open('/tags/loop_tycoon')
    expect(await screen.findByRole('heading', { name: 'Tycoon' })).toBeInTheDocument()
    expect(screen.getByText('41 with a growth figure, 4 new')).toBeInTheDocument()
    expect(screen.getByText('12 % of all tracked players')).toBeInTheDocument()
    open('/tags/aud_young')
    expect(await screen.findByText(/Fewer than 5 tracked games carry this tag/)).toBeInTheDocument()
  })
})

describe("the owner's records on a game page", () => {
  it('shows why each tag is suggested and lets the owner reject, undo or add one', async () => {
    const user = userEvent.setup()
    open('/games/404')
    expect(await screen.findByText(/word in the name: the name contains 'tower defense'/)).toBeInTheDocument()
    expect(screen.getByText('Proposed by AI (not applied until you accept)')).toBeInTheDocument()
    expect(screen.getByText('A guess from the <b>trend</b>.')).toBeInTheDocument() // text, not markup

    await user.click(screen.getAllByRole('button', { name: 'Reject' })[0])
    await user.click(screen.getByRole('button', { name: 'undo' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Add a tag' }), 'aud_young')
    await user.click(screen.getByRole('button', { name: 'Add' }))
    expect(writes()).toEqual([
      { url: '/api/games/404/tags/loop_tower_defense', method: 'PUT', body: { decision: 'rejected' } },
      { url: '/api/games/404/tags/theme_food', method: 'PUT', body: { decision: null } },
      { url: '/api/games/404/tags/aud_young', method: 'PUT', body: { decision: 'accepted' } },
    ])
    // Terms the game already has are not offered again.
    expect(within(screen.getByRole('combobox', { name: 'Add a tag' })).queryByRole('option', { name: 'Tower defense' })).toBeNull()
  })

  it('saves a play note with its rating', async () => {
    const user = userEvent.setup()
    open('/games/404')
    expect(await screen.findByText('Fast first minute.')).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Save note' })
    expect(save).toBeDisabled() // nothing typed yet
    await user.type(screen.getByRole('textbox', { name: 'New play note' }), 'Gets dull after ten minutes.')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Rating' }), '2')
    await user.click(save)
    expect(writes()).toEqual([
      { url: '/api/games/404/notes', method: 'POST', body: { notes: 'Gets dull after ten minutes.', rating: 2, minutes: null, tags: [] } },
    ])
  })

  it('records a prediction only with a reason', async () => {
    const user = userEvent.setup()
    open('/games/404')
    const record = await screen.findByRole('button', { name: 'Record' })
    expect(record).toBeDisabled()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Expectation' }), 'fall')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Horizon' }), '28')
    await user.type(screen.getByRole('textbox', { name: 'Reasoning' }), 'The jump came right after an update.')
    await user.click(record)
    expect(writes()).toEqual([
      {
        url: '/api/journal',
        method: 'POST',
        body: { game_id: 404, expect: 'fall', horizon_days: 28, reasoning: 'The jump came right after an update.' },
      },
    ])
  })

  it('says a normal player count is counted, and records that the owner does not trust it', async () => {
    const user = userEvent.setup()
    open('/games/404')
    expect(await screen.findByText('Nothing unusual found.')).toBeInTheDocument()
    expect(screen.getByText('counted')).toBeInTheDocument()
    expect(screen.getByText(/quietest hour holds 46 % of its busiest/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear my mark' })).toBeNull() // nothing to clear yet

    await user.type(screen.getByRole('textbox', { name: 'Why (optional)' }), ' never moves ')
    await user.click(screen.getByRole('button', { name: "Don't trust it" }))
    expect(writes()).toEqual([
      { url: '/api/games/404/count-mark', method: 'PUT', body: { mark: 'distrust', note: 'never moves' } },
    ])
  })

  it('shows why a count looks unusual, that it is a guess, and lets the owner overrule it', async () => {
    const user = userEvent.setup()
    const flagged = {
      ...game,
      score: { ...game.score!, labels: ['unusual_count'] },
      count: {
        ...game.count,
        flagged: true,
        set_aside: true,
        signs: ['flat_day'],
        reasons: ['On a typical day its quietest hour still holds 97% of its busiest (over 7 full days).'],
        swing_ratio: 0.97,
      },
    }
    open('/games/404', { ...ROUTES, '/api/games/404': flagged })
    expect(await screen.findByText('This count looks unusual.')).toBeInTheDocument()
    expect(screen.getByText('set aside')).toBeInTheDocument()
    expect(screen.getByText('unusual count')).toBeInTheDocument() // the badge next to the name
    expect(screen.getByText(/still holds 97% of its busiest/)).toBeInTheDocument()
    expect(screen.getByText(/cannot tell bots from real players/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Trust it' }))
    expect(writes()).toEqual([{ url: '/api/games/404/count-mark', method: 'PUT', body: { mark: 'trust', note: '' } }])
  })

  it("shows the API's own reason when a write is refused", async () => {
    const user = userEvent.setup()
    open('/games/404')
    await screen.findByRole('button', { name: 'Record' })
    vi.stubGlobal('fetch', async () => Response.json({ detail: 'this game has no recent player data' }, { status: 422 }))
    await user.type(screen.getByRole('textbox', { name: 'Reasoning' }), 'x')
    await user.click(screen.getByRole('button', { name: 'Record' }))
    expect(await screen.findByText('this game has no recent player data')).toBeInTheDocument()
  })
})

describe('Journal', () => {
  it('puts the owner and the method side by side, and counts unchecked calls apart', async () => {
    open('/journal')
    expect(await screen.findByText('right on 1 of 2 checked')).toBeInTheDocument()
    expect(screen.getByText('50 %')).toBeInTheDocument()
    expect(screen.getByText('its momentum score was right on 2 of 2')).toBeInTheDocument()
    expect(screen.getByText('the game had no data when due')).toBeInTheDocument()
    expect(screen.getByText('no data to check')).toBeInTheDocument()
    expect(screen.getByText('it held (+3 %)')).toBeInTheDocument()
    expect(screen.getByText('it fell (−46 %)')).toBeInTheDocument()
    expect(screen.getByText('after it is checked')).toBeInTheDocument() // no lesson before the outcome
    expect(screen.getByText('no score')).toBeInTheDocument()
  })

  it('saves a lesson for a settled prediction', async () => {
    const user = userEvent.setup()
    open('/journal')
    const input = await screen.findByRole('textbox', { name: 'Lesson for prediction 3' })
    await user.type(input, 'Old games fall faster.')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(writes()).toEqual([{ url: '/api/journal/3/lesson', method: 'PUT', body: { lesson: 'Old games fall faster.' } }])
    expect(screen.getByRole('textbox', { name: 'Lesson for prediction 2' })).toHaveValue('Jumps fade.')
  })
})

describe('ideas', () => {
  const IDEA_ROUTES = { ...ROUTES, '/api/ideas': [idea], '/api/ideas/1': ideaDetail }

  it('lists ideas with their status, and says so when there are none', async () => {
    open('/ideas', IDEA_ROUTES)
    const link = await screen.findByRole('link', { name: 'Dino Park Tycoon' })
    expect(link).toHaveAttribute('href', '/ideas/1')
    expect(screen.getByText('Exploring')).toBeInTheDocument()
    expect(screen.getByText('It never rates an idea.', { exact: false })).toBeInTheDocument()
  })

  it('saves a new idea with the chosen tags and opens it', async () => {
    const user = userEvent.setup()
    open('/ideas', { ...IDEA_ROUTES, '/api/ideas': [] })
    expect(await screen.findByText(/No ideas yet/)).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Save idea' })
    expect(save).toBeDisabled() // a title and a pitch are needed
    await user.type(screen.getByRole('textbox', { name: 'Title' }), 'Dino Park Tycoon')
    await user.type(screen.getByRole('textbox', { name: 'Pitch' }), 'Catch the breakouts.')
    await user.click(await screen.findByRole('button', { name: 'Tycoon' }))
    expect(screen.getByRole('button', { name: 'Tycoon' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(save)
    expect(writes()).toEqual([
      { url: '/api/ideas', method: 'POST', body: { title: 'Dino Park Tycoon', pitch: 'Catch the breakouts.', notes: null, tags: ['loop_tycoon'] } },
    ])
    // The new idea's own page opens (the fake API answers id 1).
    expect(await screen.findByRole('heading', { name: 'What could not be established' })).toBeInTheDocument()
  })

  it('shows what is unknown as unknown, and marks guessed tags', async () => {
    open('/ideas/1', IDEA_ROUTES)
    expect(await screen.findByRole('heading', { name: 'Dino Park Tycoon' })).toBeInTheDocument()
    // The gaps come first and are shown word for word.
    expect(screen.getByText(/Only 2 tracked games carry 'Tower defense'/)).toBeInTheDocument()
    expect(screen.getByText(/By itself it is not evidence of demand/)).toBeInTheDocument()

    // A tag without a demand row: dashes, never zeros.
    const towerDemand = screen.getAllByRole('row').find((row) => within(row).queryByRole('link', { name: 'Tower defense' }))!
    expect(within(towerDemand).getAllByText('–')).toHaveLength(5)
    expect(within(towerDemand).queryByText('0 %')).toBeNull()

    // A game with no score: its size is one reading, its growth is unknown, its tag is a guess.
    const unscored = screen.getByRole('link', { name: 'Wobbly <b>Tower</b> Defenders' }).closest('tr')!
    expect(within(unscored).getByText('one reading')).toBeInTheDocument()
    expect(within(unscored).getByText('Tower defense ?')).toBeInTheDocument()
    expect(within(unscored).getAllByText('–').length).toBeGreaterThanOrEqual(2)
    // The name came from outside: it is shown as text, not turned into markup.
    expect(document.querySelector('td b')).toBeNull()

    const scored = screen.getByRole('link', { name: 'Lava Llama Tycoon' }).closest('tr')!
    expect(within(scored).getByText('+50 %')).toBeInTheDocument()
    expect(within(scored).getByText('Rapid breakouts')).toBeInTheDocument()
    expect(screen.getByText(/0 tracked games share at least 2 of the 2 tags; 56 tracked games share at least 1/)).toBeInTheDocument()

    // The page offers evidence and a place for the owner's verdict. It gives no advice itself.
    const page = document.querySelector('main')?.textContent?.toLowerCase() ?? ''
    for (const word of ['recommend', 'you should', 'good idea', 'promising']) expect(page).not.toContain(word)
    expect(screen.getByText('No verdict yet.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Download note' })).toHaveAttribute('href', '/api/export/ideas/1.md')
  })

  it('saves a verdict only with a reason, together with the evidence', async () => {
    const user = userEvent.setup()
    open('/ideas/1', IDEA_ROUTES)
    const save = await screen.findByRole('button', { name: 'Save today’s evidence' })
    expect(save).toBeEnabled() // keeping the evidence needs no reason
    await user.selectOptions(screen.getByRole('combobox', { name: 'Verdict' }), 'park')
    const decide = screen.getByRole('button', { name: 'Save verdict with today’s evidence' })
    expect(decide).toBeDisabled() // a verdict does
    await user.type(screen.getByRole('textbox', { name: 'Reasoning' }), 'Tower defense is too thin to judge.')
    await user.click(decide)
    expect(writes()).toEqual([
      { url: '/api/ideas/1/reports', method: 'POST', body: { verdict: 'park', reasoning: 'Tower defense is too thin to judge.' } },
    ])
  })

  it('shows the latest verdict and lets a saved report be downloaded as it was', async () => {
    const decided = {
      ...ideaDetail,
      idea: { ...idea, status: 'pursue', status_at: 1_796_256_000, reports: 2 },
      reports: [
        { report_id: 5, created_at: 1_796_342_400, verdict: null, reasoning: null, method_version: '2026.12-1', score_run_id: 4 },
        { report_id: 4, created_at: 1_796_256_000, verdict: 'pursue', reasoning: 'Tycoon demand is broad.', method_version: '2026.12-1', score_run_id: 4 },
      ],
    }
    open('/ideas/1', { ...IDEA_ROUTES, '/api/ideas/1': decided })
    expect(await screen.findByText('Tycoon demand is broad.', { selector: 'p' })).toBeInTheDocument()
    expect(screen.getByText(/decided 3 Dec 2026/)).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'Download as saved' })
    expect(links.map((a) => a.getAttribute('href'))).toEqual([
      '/api/export/ideas/1.md?report_id=5',
      '/api/export/ideas/1.md?report_id=4',
    ])
    expect(screen.getByText('evidence only')).toBeInTheDocument()
  })

  it('adds and removes reference games', async () => {
    const user = userEvent.setup()
    const withRef = {
      ...ideaDetail,
      evidence: { ...ideaDetail.evidence, references: [ideaGame({ note: 'the loop I want' })] },
    }
    open('/ideas/1', { ...IDEA_ROUTES, '/api/ideas/1': withRef })
    expect(await screen.findByText('the loop I want')).toBeInTheDocument()
    // The game that is already a reference offers no second "make reference".
    expect(screen.queryByRole('button', { name: 'Make Lava Llama Tycoon a reference' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Make Wobbly <b>Tower</b> Defenders a reference' }))
    await user.click(screen.getByRole('button', { name: 'Remove Lava Llama Tycoon from the references' }))
    const add = screen.getByRole('button', { name: 'Add reference' })
    expect(add).toBeDisabled()
    await user.type(screen.getByRole('spinbutton', { name: 'Game id' }), '12')
    await user.type(screen.getByRole('textbox', { name: 'Why this game' }), 'same audience')
    await user.click(add)
    expect(writes()).toEqual([
      { url: '/api/ideas/1/references/7', method: 'PUT', body: { note: null } },
      { url: '/api/ideas/1/references/404', method: 'DELETE', body: undefined },
      { url: '/api/ideas/1/references/12', method: 'PUT', body: { note: 'same audience' } },
    ])
  })

  it('asks twice before deleting an idea', async () => {
    const user = userEvent.setup()
    open('/ideas/1', IDEA_ROUTES)
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    expect(writes()).toEqual([])
    expect(screen.getByText(/There is no undo/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Delete for good' }))
    expect(writes()).toEqual([{ url: '/api/ideas/1', method: 'DELETE', body: undefined }])
  })
})
