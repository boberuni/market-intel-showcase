import type { ReactNode } from 'react'
import { Link } from 'react-router'

import type { GameRow } from '../api/types'
import { fmtInt, fmtPctFromLog, fmtSigned, TIER_TEXT } from '../lib/format'
import { useMeta } from '../lib/meta'
import { ConfidenceBadge, FlagTags, Tag } from './ui'

const NUM = 'px-3 py-3 text-right tabular-nums'
const HEAD = 't-label px-3 py-2.5 whitespace-nowrap text-ink-3'

/**
 * A plain table of games with their latest scores (Search, Watchlist).
 * `extra` adds one more column at the end, for example a note or a Remove button.
 */
export function GameTable({
  rows,
  extra,
}: {
  rows: GameRow[]
  extra?: { header: string; cell: (row: GameRow) => ReactNode }
}) {
  const meta = useMeta()
  const titles = new Map(meta?.categories.map((c) => [c.key, c.title]))
  return (
    <div className="overflow-x-auto rounded-xl border border-line bg-surface">
      <table className="w-full border-collapse text-left">
        <thead className="bg-subtle">
          <tr>
            <th className={`${HEAD} pl-5`}>Game</th>
            <th className={HEAD}>Followed</th>
            <th className={`${HEAD} text-right`}>Players</th>
            <th className={`${HEAD} text-right`}>Growth G</th>
            <th className={`${HEAD} text-right`}>Trend / day</th>
            <th className={HEAD}>Confidence</th>
            <th className={HEAD}>Listed in</th>
            {extra ? <th className={`${HEAD} pr-5`}>{extra.header}</th> : null}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.game.game_id} className="border-t border-line align-middle">
              <td className="py-3 pr-3 pl-5">
                <Link to={`/games/${row.game.game_id}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
                  {row.game.name ?? `Game ${row.game.game_id}`}
                </Link>
                <p className="t-small text-ink-3">{row.game.genre ?? 'Genre unknown'}</p>
              </td>
              <td className="t-small px-3 py-3 text-ink-2">{TIER_TEXT[row.game.tier] ?? row.game.tier}</td>
              <td className={`${NUM} text-ink`}>{fmtInt(row.recent_mean)}</td>
              <td className={`${NUM} font-medium text-ink`}>{fmtSigned(row.growth)}</td>
              <td className={`${NUM} text-ink-2`}>{fmtPctFromLog(row.slope14)}</td>
              <td className="px-3 py-3">
                <ConfidenceBadge level={row.confidence} />
              </td>
              <td className="px-3 py-3">
                <span className="flex flex-wrap gap-1.5">
                  {row.categories.map((key) => (
                    <Link key={key} to={`/categories/${key}`}>
                      <Tag tone="accent">{titles.get(key) ?? key}</Tag>
                    </Link>
                  ))}
                  <FlagTags labels={row.labels} />
                </span>
              </td>
              {extra ? <td className="py-3 pr-5 pl-3">{extra.cell(row)}</td> : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
