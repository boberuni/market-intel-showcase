import { useState } from 'react'
import { Link, useParams } from 'react-router'

import { api } from '../api/client'
import type { TagDemand, TagProposal } from '../api/types'
import { GameTable } from '../components/GameTable'
import { LineChart } from '../components/LineChart'
import { Card, Empty, ErrorBox, EvidenceChip, Loading, PageHeader, StatTile } from '../components/ui'
import { fmtInt, fmtPctFromLog, fmtShare, fmtSigned } from '../lib/format'
import { useAction } from '../lib/useAction'
import { useApi } from '../lib/useApi'

const HEAD = 't-label px-3 py-2.5 whitespace-nowrap text-ink-3'
const NUM = 'px-3 py-2.5 text-right tabular-nums'
const ACCENT = '#4338ca'

type SortKey = 'players' | 'growth' | 'growing_share' | 'games' | 'new_entrants' | 'top3_share'

const COLUMNS: { key: SortKey; label: string; help: string }[] = [
  { key: 'games', label: 'Games', help: 'Tracked games carrying this tag.' },
  { key: 'players', label: 'Players', help: 'Summed recent players of those games.' },
  { key: 'growth', label: 'Growth', help: 'Change of the summed players, week over week, as a percentage.' },
  { key: 'growing_share', label: 'Growing', help: 'Share of its games that are clearly growing themselves.' },
  { key: 'new_entrants', label: 'New', help: 'Tagged games that are new.' },
  { key: 'top3_share', label: 'Top 3 hold', help: 'Share of the players held by the three biggest games.' },
]

/** AI suggestions waiting for a yes or no. Shown only when there are some. */
function Proposals({ proposals, onChanged }: { proposals: TagProposal[]; onChanged: () => void }) {
  const action = useAction(onChanged)
  if (proposals.length === 0) return null
  return (
    <Card className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        <h2 className="t-h3 flex-1 text-ink">
          {proposals.length} AI {proposals.length === 1 ? 'suggestion' : 'suggestions'} waiting for you
        </h2>
        <EvidenceChip level="opinion" />
      </div>
      <p className="t-small text-ink-3">These came from an evidence pack. None of them applies to anything until you accept it.</p>
      <ul className="flex flex-col">
        {proposals.map((p) => (
          <li key={`${p.game.game_id}:${p.term}`} className="flex items-center gap-3 border-t border-line py-2 first:border-t-0">
            <span className="min-w-0 flex-1">
              <Link to={`/games/${p.game.game_id}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
                {p.game.name ?? `Game ${p.game.game_id}`}
              </Link>
              <span className="t-body text-ink-2"> → {p.label}</span>
              <span className="t-small block text-ink-3">
                {p.confidence} confidence: {p.reason}
              </span>
            </span>
            <button
              type="button"
              className="t-small font-medium text-accent hover:underline"
              disabled={action.busy}
              onClick={() => action.run(() => api.decideTag(p.game.game_id, p.term, 'accepted'))}
            >
              Accept
            </button>
            <button
              type="button"
              className="t-small font-medium text-accent hover:underline"
              disabled={action.busy}
              onClick={() => action.run(() => api.decideTag(p.game.game_id, p.term, 'rejected'))}
            >
              Reject
            </button>
          </li>
        ))}
      </ul>
      {action.error ? (
        <p className="t-small text-down" role="alert">
          {action.error}
        </p>
      ) : null}
    </Card>
  )
}

function sorted(rows: TagDemand[], key: SortKey): TagDemand[] {
  // Unknown values go last whatever the column: unknown is not the same as lowest.
  return [...rows].sort((a, b) => {
    const x = a[key]
    const y = b[key]
    if (x == null && y == null) return a.label.localeCompare(b.label)
    if (x == null) return 1
    if (y == null) return -1
    return y - x
  })
}

export function TagsPage() {
  const tags = useApi(() => api.tags(), [])
  const proposals = useApi(() => api.tagProposals(), [])
  const [sort, setSort] = useState<SortKey>('players')

  if (tags.error) return <ErrorBox error={tags.error} onRetry={tags.reload} />
  if (!tags.data) return <Loading what="Loading tags" />

  return (
    <>
      <PageHeader title="Tags" sub="Demand by kind of game: which gameplay loops and themes are gaining players, and who holds them." />

      <div className="flex gap-3 rounded-lg bg-accent-subtle px-4 py-3">
        <span className="shrink-0">
          <EvidenceChip level="hypothesis" />
        </span>
        <p className="t-body text-ink">
          Most tags are suggested by a word in a game's name, which is weak evidence. Read each row as a question worth
          looking into, not as a finding. Tags carried by fewer than 5 tracked games are left out.
        </p>
      </div>

      {proposals.data ? (
        <Proposals
          proposals={proposals.data}
          onChanged={() => {
            proposals.reload()
            tags.reload()
          }}
        />
      ) : null}

      {tags.data.length === 0 ? (
        <Empty>No tag has enough games yet. Tags are suggested when scores are computed (`mi analyze`).</Empty>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-line bg-surface">
          <table className="w-full border-collapse text-left">
            <thead className="bg-subtle">
              <tr>
                <th className={`${HEAD} pl-5`}>Tag</th>
                {COLUMNS.map((column) => (
                  <th key={column.key} className={`${HEAD} text-right`} aria-sort={sort === column.key ? 'descending' : 'none'}>
                    <button
                      type="button"
                      title={column.help}
                      className={`uppercase tracking-[0.04em] ${sort === column.key ? 'text-ink underline' : 'hover:text-ink'}`}
                      onClick={() => setSort(column.key)}
                    >
                      {column.label}
                    </button>
                  </th>
                ))}
                <th className={`${HEAD} text-right`} title="Median likes of the tagged games.">
                  Likes
                </th>
                <th className={`${HEAD} pr-5 text-right`} title="Median days since the tagged games were last updated.">
                  Last update
                </th>
              </tr>
            </thead>
            <tbody>
              {sorted(tags.data, sort).map((t) => (
                <tr key={t.term} className="border-t border-line">
                  <td className="py-2.5 pr-3 pl-5">
                    <Link to={`/tags/${t.term}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
                      {t.label}
                    </Link>
                    <span className="t-small block text-ink-3">{t.facet_title}</span>
                  </td>
                  <td className={`${NUM} text-ink-2`}>
                    {fmtInt(t.games)}
                    <span className="text-ink-3"> ({t.scored} scored)</span>
                  </td>
                  <td className={`${NUM} text-ink`}>
                    {fmtInt(t.players)}
                    {t.set_aside_games ? (
                      <span
                        className="t-small block text-warn"
                        title="The same total without the games whose player count looks unusual or that you distrust."
                      >
                        {fmtInt(t.players_trusted)} without {t.set_aside_games} set aside
                      </span>
                    ) : null}
                  </td>
                  <td className={`${NUM} font-medium text-ink`}>
                    {fmtPctFromLog(t.growth)}
                    {t.set_aside_games && t.growth_trusted != null ? (
                      <span className="t-small block font-normal text-warn">{fmtPctFromLog(t.growth_trusted)} without</span>
                    ) : null}
                  </td>
                  <td className={`${NUM} text-ink-2`}>{fmtShare(t.growing_share)}</td>
                  <td className={`${NUM} text-ink-2`}>{fmtInt(t.new_entrants)}</td>
                  <td className={`${NUM} text-ink-2`}>{fmtShare(t.top3_share)}</td>
                  <td className={`${NUM} text-ink-2`}>{t.median_likes != null ? `${t.median_likes.toFixed(0)} %` : '–'}</td>
                  <td className={`${NUM} pr-5 text-ink-2`}>
                    {t.median_update_age_days != null ? `${t.median_update_age_days.toFixed(0)} d ago` : '–'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="t-small border-t border-line px-5 py-3 text-ink-3">
            Growth compares the summed players of a tag's games over the last 3 days with the same weekdays a week
            earlier. A tag can grow because one giant grew: "Growing" shows how broad the rise is. Where a tag holds
            games whose player count looks unusual (bots, or idle players), the total is also shown without them.
          </p>
        </div>
      )}
    </>
  )
}

export function TagPage() {
  const { term = '' } = useParams()
  const tag = useApi(() => api.tag(term), [term])

  if (tag.error) return <ErrorBox error={tag.error} onRetry={tag.reload} />
  if (!tag.data || tag.data.term !== term) return <Loading what="Loading the tag" />
  const t = tag.data
  const d = t.demand
  const history = t.history.filter((h) => h.players != null).map((h): [number, number | null] => [h.computed_at * 1000, h.players])

  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Tags', to: '/tags' }, { label: t.label }]}
        title={t.label}
        sub={`${t.facet_title}. ${t.description}`}
      />

      {d ? (
        <div className="flex flex-wrap gap-4">
          <StatTile label="Games" value={fmtInt(d.games)} sub={`${d.scored} with a growth figure, ${d.new_entrants} new`} />
          <StatTile label="Players" value={fmtInt(d.players)} sub={`${fmtShare(d.players_share)} of all tracked players`} />
          <StatTile
            label="Growth"
            value={fmtPctFromLog(d.growth)}
            sub={d.growth == null ? 'too few games with a growth figure' : `vs market ${fmtSigned(d.growth_relative)}, ${fmtShare(d.growing_share)} of its games growing`}
          />
          <StatTile label="Top 3 hold" value={fmtShare(d.top3_share)} sub={`concentration index ${d.hhi != null ? d.hhi.toFixed(2) : '–'} (1 = one game has it all)`} />
        </div>
      ) : (
        <p className="t-body rounded-lg bg-subtle px-4 py-3 text-ink-2">
          Fewer than {t.min_games} tracked games carry this tag, so no demand figures are computed for it.
        </p>
      )}

      {history.length >= 2 ? (
        <Card className="flex flex-col gap-3">
          <div className="flex items-center gap-2">
            <h2 className="t-h3 flex-1 text-ink">Players in this tag, day by day</h2>
            <EvidenceChip level="hypothesis" />
          </div>
          <LineChart
            series={[{ name: 'Summed players', colour: ACCENT, points: history }]}
            ariaLabel={`Summed players of games tagged ${t.label}, by day`}
            height={200}
          />
          <p className="t-small text-ink-3">
            One point per day, from that day's last scoring run. The set of tagged games can change, so a step may be
            a game being tagged, not players arriving.
          </p>
        </Card>
      ) : null}

      {t.games.length ? <GameTable rows={t.games} /> : <Empty>No tracked game carries this tag.</Empty>}
    </>
  )
}
