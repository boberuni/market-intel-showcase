import { useState } from 'react'

import { api } from '../api/client'
import type { WatchItem } from '../api/types'
import { GameTable } from '../components/GameTable'
import { Empty, ErrorBox, Loading, PageHeader } from '../components/ui'
import { fmtDate } from '../lib/format'
import { useApi } from '../lib/useApi'

/** One watched game's note and its Remove button. Saving a note is the only edit on this page. */
function WatchCell({ item, onChanged }: { item: WatchItem; onChanged: () => void }) {
  const id = item.row.game.game_id
  const [note, setNote] = useState(item.note ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const dirty = note !== (item.note ?? '')

  const run = async (action: () => Promise<void>) => {
    setBusy(true)
    setError(undefined)
    try {
      await action()
      onChanged()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-2">
        <input
          aria-label={`Note for ${item.row.game.name ?? `game ${id}`}`}
          value={note}
          maxLength={200}
          onChange={(event) => setNote(event.target.value)}
          placeholder="Add a note"
          className="t-small w-44 rounded-md border border-line-strong bg-surface px-2 py-1 text-ink placeholder:text-ink-3"
        />
        {dirty ? (
          <button
            type="button"
            className="t-small font-medium text-accent hover:underline"
            disabled={busy}
            onClick={() => run(() => api.watch(id, note.trim() || null))}
          >
            Save
          </button>
        ) : null}
        <button
          type="button"
          className="t-small font-medium text-down hover:underline"
          disabled={busy}
          onClick={() => run(() => api.unwatch(id))}
        >
          Remove
        </button>
      </div>
      <span className="t-small text-ink-3">{error ?? `since ${fmtDate(item.added_at)}`}</span>
    </div>
  )
}

export function WatchlistPage() {
  const watchlist = useApi(() => api.watchlist(), [])
  const items = watchlist.data ?? []
  const byId = new Map(items.map((item) => [item.row.game.game_id, item]))

  return (
    <>
      <PageHeader
        title="Watchlist"
        sub="Games you chose to keep an eye on. A watched game is always followed hour by hour, whatever its size."
      />
      {watchlist.error ? (
        <ErrorBox error={watchlist.error} onRetry={watchlist.reload} />
      ) : !watchlist.data ? (
        <Loading what="Loading the watchlist" />
      ) : items.length === 0 ? (
        <Empty>Nothing is being watched. Open a game and press Watch to add it here.</Empty>
      ) : (
        <GameTable
          rows={items.map((item) => item.row)}
          extra={{
            header: 'Note',
            cell: (row) => {
              const item = byId.get(row.game.game_id)
              return item ? <WatchCell key={`${row.game.game_id}:${item.note ?? ''}`} item={item} onChanged={watchlist.reload} /> : null
            },
          }}
        />
      )}
    </>
  )
}
