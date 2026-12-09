import { useState } from 'react'
import { Link } from 'react-router'

import { api } from '../api/client'
import { LineChart, type ChartSeries } from '../components/LineChart'
import { Button, Card, Empty, ErrorBox, FlagTags, Loading, PageHeader, Segmented } from '../components/ui'
import { COMPARE_MAX, useCompareList } from '../lib/compareList'
import { fmtInt, fmtPctFromLog, fmtSigned } from '../lib/format'
import { indexTo100, type ChartPoint } from '../lib/series'
import { useApi } from '../lib/useApi'

/**
 * Eight colours for eight games, in a fixed order.
 *
 * This is a published categorical palette whose order was checked so that neighbouring colours
 * stay distinguishable for colour-blind readers. A game keeps its slot (and colour) until it
 * is removed. Four of the colours are light on a white background, which is why every series
 * is also named in the legend, the tooltip and the table below the chart.
 */
const SLOT_COLOURS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']

function AddGame({ onAdd, disabled, has }: { onAdd: (id: number) => void; disabled: boolean; has: (id: number) => boolean }) {
  const [text, setText] = useState('')
  const q = text.trim()
  const found = useApi(() => (q.length >= 2 ? api.games({ q, limit: 6 }) : Promise.resolve(undefined)), [q])
  return (
    <div className="flex flex-col gap-2">
      <label className="flex flex-col gap-1">
        <span className="t-label text-ink-3">Add a game</span>
        <input
          type="search"
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={disabled ? `The list is full (${COMPARE_MAX} games)` : 'Type at least 2 letters of a name'}
          disabled={disabled}
          className="t-body w-full max-w-md rounded-lg border border-line-strong bg-surface px-3 py-2 text-ink placeholder:text-ink-3 disabled:bg-subtle"
        />
      </label>
      {q.length >= 2 && found.data ? (
        found.data.items.length === 0 ? (
          <p className="t-small text-ink-3">No tracked game matches "{q}".</p>
        ) : (
          <ul className="flex max-w-md flex-col rounded-lg border border-line bg-surface">
            {found.data.items.map((row) => (
              <li key={row.game.game_id} className="flex items-center gap-3 border-t border-line px-3 py-2 first:border-t-0">
                <span className="t-body min-w-0 flex-1 truncate text-ink">{row.game.name ?? `Game ${row.game.game_id}`}</span>
                <span className="t-small text-ink-3 tabular-nums">{fmtInt(row.recent_mean)}</span>
                <button
                  type="button"
                  className="t-small font-medium text-accent hover:underline disabled:text-ink-3 disabled:no-underline"
                  disabled={disabled || has(row.game.game_id)}
                  onClick={() => onAdd(row.game.game_id)}
                >
                  {has(row.game.game_id) ? 'Added' : 'Add'}
                </button>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  )
}

export function ComparePage() {
  const list = useCompareList()
  const [days, setDays] = useState(30)
  const [mode, setMode] = useState<'indexed' | 'players'>('indexed')
  const idsKey = list.ids.join(',')
  const compare = useApi(() => (list.ids.length ? api.compare(list.ids, days) : Promise.resolve(undefined)), [idsKey, days])

  const games = compare.data?.games ?? []
  const colourOf = (id: number) => SLOT_COLOURS[list.slots.indexOf(id)] ?? '#667085'
  const series: ChartSeries[] = games.map((g) => {
    const values = mode === 'indexed' ? indexTo100(g.values) : g.values
    return {
      name: g.game.name ?? `Game ${g.game.game_id}`,
      colour: colourOf(g.game.game_id),
      points: (compare.data?.days ?? []).map((day, i): ChartPoint => [day * 1000, values[i] ?? null]),
    }
  })

  return (
    <>
      <PageHeader
        title="Compare"
        sub={`Daily players of up to ${COMPARE_MAX} games on one time axis.`}
        actions={list.ids.length ? <Button onClick={list.clear}>Clear list</Button> : undefined}
      />

      <AddGame onAdd={list.add} disabled={list.full} has={list.has} />

      {list.ids.length === 0 ? (
        <Empty>
          Nothing to compare yet. Add games here, or use "Add to compare" on a game page or in a category list.
        </Empty>
      ) : compare.error ? (
        <ErrorBox error={compare.error} onRetry={compare.reload} />
      ) : !compare.data ? (
        <Loading what="Loading the comparison" />
      ) : (
        <>
          <Card className={`flex flex-col gap-3 ${compare.loading ? 'opacity-60' : ''}`}>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="t-h3 flex-1 text-ink">{mode === 'indexed' ? 'Players, first day = 100' : 'Players (daily average)'}</h2>
              <Segmented
                label="Scale"
                value={mode}
                onChange={setMode}
                options={[
                  { value: 'indexed', label: 'Indexed' },
                  { value: 'players', label: 'Players' },
                ]}
              />
              <Segmented
                label="Time range"
                value={days}
                onChange={setDays}
                options={[
                  { value: 14, label: '14 days' },
                  { value: 30, label: '30 days' },
                  { value: 90, label: '90 days' },
                ]}
              />
            </div>
            <LineChart
              series={series}
              ariaLabel="Daily players of the compared games"
              fromZero={mode === 'players'}
              valueFormat={mode === 'indexed' ? (v) => v.toFixed(0) : fmtInt}
              height={320}
            />
            <p className="t-small text-ink-3">
              {mode === 'indexed'
                ? 'Each line starts at 100 on its first day with data, so games of very different size can share one axis.'
                : 'Raw daily averages. A large game will flatten the small ones: switch to Indexed to compare shapes.'}{' '}
              Gaps are days with no valid reading.
            </p>
          </Card>

          <div className="overflow-x-auto rounded-xl border border-line bg-surface">
            <table className="w-full border-collapse text-left">
              <thead className="bg-subtle">
                <tr>
                  {['Game', 'Data', 'Players', 'Growth G', 'Trend / day', 'Flags', ''].map((h, i) => (
                    <th key={i} className={`t-label px-3 py-2.5 text-ink-3 ${i === 0 ? 'pl-5' : ''} ${i >= 2 && i <= 4 ? 'text-right' : ''}`}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {games.map((g) => (
                  <tr key={g.game.game_id} className="border-t border-line align-middle">
                    <td className="py-3 pr-3 pl-5">
                      <span className="flex items-center gap-2">
                        <span className="h-0.5 w-4 shrink-0 rounded-full" style={{ background: colourOf(g.game.game_id) }} aria-hidden="true" />
                        <Link to={`/games/${g.game.game_id}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
                          {g.game.name ?? `Game ${g.game.game_id}`}
                        </Link>
                      </span>
                    </td>
                    <td className="t-small px-3 py-3 text-ink-2">{g.basis === 'hour' ? 'hourly' : 'daily only'}</td>
                    <td className="px-3 py-3 text-right text-ink tabular-nums">{fmtInt(g.recent_mean)}</td>
                    <td className="px-3 py-3 text-right font-medium text-ink tabular-nums">{fmtSigned(g.growth)}</td>
                    <td className="px-3 py-3 text-right text-ink-2 tabular-nums">{fmtPctFromLog(g.slope14)}</td>
                    <td className="px-3 py-3">
                      <FlagTags labels={g.labels} />
                    </td>
                    <td className="py-3 pr-5 pl-3 text-right">
                      <button type="button" className="t-small font-medium text-accent hover:underline" onClick={() => list.remove(g.game.game_id)}>
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  )
}
