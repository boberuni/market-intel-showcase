import { useEffect, useState } from 'react'

import { api, type GameSort } from '../api/client'
import { GameTable } from '../components/GameTable'
import { Button, Empty, ErrorBox, Loading, PageHeader } from '../components/ui'
import { fmtInt } from '../lib/format'
import { useApi } from '../lib/useApi'

const PAGE = 50
const SORTS: { value: GameSort; label: string }[] = [
  { value: 'players', label: 'Players' },
  { value: 'growth', label: 'Growth G' },
  { value: 'trend', label: 'Trend per day' },
  { value: 'momentum', label: 'Momentum score' },
  { value: 'name', label: 'Name' },
]

/** Wait until typing pauses before asking the API, so each keystroke is not a request. */
function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return settled
}

export function SearchPage() {
  const [text, setText] = useState('')
  const [sort, setSort] = useState<GameSort>('players')
  const [order, setOrder] = useState<'asc' | 'desc'>('desc')
  const [offset, setOffset] = useState(0)
  const q = useDebounced(text.trim(), 250)

  // A new search or sort starts again from the first page.
  const fromStart = <T,>(setter: (value: T) => void) => (value: T) => {
    setter(value)
    setOffset(0)
  }

  const games = useApi(() => api.games({ q, sort, order, limit: PAGE, offset }), [q, sort, order, offset])
  const total = games.data?.total ?? 0

  return (
    <>
      <PageHeader title="Search" sub="Every game this tool tracks, with its latest scores. Search by name, place id or game id." />

      {/* Filters sit in one row above the content they control. */}
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex min-w-[260px] flex-1 flex-col gap-1">
          <span className="t-label text-ink-3">Name or id</span>
          <input
            type="search"
            value={text}
            onChange={(event) => fromStart(setText)(event.target.value)}
            placeholder="for example: tycoon"
            className="t-body rounded-lg border border-line-strong bg-surface px-3 py-2 text-ink placeholder:text-ink-3"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="t-label text-ink-3">Sort by</span>
          <select
            value={sort}
            onChange={(event) => fromStart(setSort)(event.target.value as GameSort)}
            className="t-body rounded-lg border border-line-strong bg-surface px-3 py-2 text-ink"
          >
            {SORTS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="t-label text-ink-3">Order</span>
          <select
            value={order}
            onChange={(event) => fromStart(setOrder)(event.target.value as 'asc' | 'desc')}
            className="t-body rounded-lg border border-line-strong bg-surface px-3 py-2 text-ink"
          >
            <option value="desc">{sort === 'name' ? 'Z to A' : 'Highest first'}</option>
            <option value="asc">{sort === 'name' ? 'A to Z' : 'Lowest first'}</option>
          </select>
        </label>
      </div>

      {games.error ? (
        <ErrorBox error={games.error} onRetry={games.reload} />
      ) : !games.data ? (
        <Loading what="Loading games" />
      ) : total === 0 ? (
        <Empty>{q ? `No tracked game matches "${q}".` : 'No games are tracked yet.'}</Empty>
      ) : (
        <div className={`flex flex-col gap-3 ${games.loading ? 'opacity-60' : ''}`}>
          <GameTable rows={games.data.items} />
          <div className="flex items-center gap-3">
            <p className="t-small flex-1 text-ink-3">
              {fmtInt(offset + 1)} to {fmtInt(offset + games.data.items.length)} of {fmtInt(total)}. Games without a
              score come last whichever way the list is sorted: unknown is not the same as lowest.
            </p>
            <Button onClick={() => setOffset(Math.max(0, offset - PAGE))} disabled={offset === 0}>
              Previous
            </Button>
            <Button onClick={() => setOffset(offset + PAGE)} disabled={offset + PAGE >= total}>
              Next
            </Button>
          </div>
        </div>
      )}
    </>
  )
}
