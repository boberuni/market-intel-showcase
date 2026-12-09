import { Link } from 'react-router'

import { api } from '../api/client'
import type { Category } from '../api/types'
import { LineChart } from '../components/LineChart'
import { Sparkline } from '../components/Sparkline'
import { Card, ErrorBox, EvidenceChip, Loading, PageHeader, StatTile } from '../components/ui'
import { rankedText } from '../lib/categories'
import { DAY, EVIDENCE_HELP, fmtDate, fmtInt, fmtPct } from '../lib/format'
import { weekChange } from '../lib/series'
import { useApi } from '../lib/useApi'

const ACCENT = '#4338ca'

function CategoryCard({ category }: { category: Category }) {
  return (
    <Card className="flex flex-col gap-2.5">
      <div>
        <h3 className="t-h3 text-ink">
          <Link to={`/categories/${category.key}`} className="hover:text-accent hover:underline">
            {category.title}
          </Link>
        </h3>
        <p className="t-small text-ink-3">
          {category.listed} listed of {category.eligible} eligible
        </p>
      </div>
      {category.members.length === 0 ? (
        <p className="t-small text-ink-3">No game qualifies right now.</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {category.members.slice(0, 3).map((member) => (
            <li key={member.game.game_id} className="flex items-center gap-2">
              <Link
                to={`/games/${member.game.game_id}`}
                className="t-small min-w-0 flex-1 truncate font-medium text-ink hover:text-accent hover:underline"
              >
                {member.game.name ?? `Game ${member.game.game_id}`}
              </Link>
              <Sparkline values={member.spark} width={44} height={18} />
              <span className="t-small w-14 text-right font-medium text-ink tabular-nums">
                {rankedText(category.key, member)}
              </span>
            </li>
          ))}
        </ul>
      )}
      <Link to={`/categories/${category.key}`} className="t-small mt-auto font-medium text-accent hover:underline">
        View all
      </Link>
    </Card>
  )
}

export function Overview() {
  const overview = useApi(() => api.overview(), [])
  const health = useApi(() => api.health(), [])

  if (overview.error) return <ErrorBox error={overview.error} onRetry={overview.reload} />
  if (!overview.data) return <Loading what="Loading the overview" />

  const { meta, categories, market_index: index } = overview.data
  const run = meta.score_run
  const change = weekChange(index)
  const segment = index[index.length - 1]?.segment
  const points = index.filter((p) => p.segment === segment).map((p): [number, number] => [p.day * 1000, p.index_value])

  return (
    <>
      <PageHeader
        title="Overview"
        sub={
          run
            ? `Windows end on ${fmtDate(run.anchor_day - DAY)} (the last complete day). Rankings cover tracked games only.`
            : 'No scores have been computed yet. Run `mi analyze`.'
        }
      />

      <div className="flex flex-wrap gap-4">
        <StatTile
          label="Tracked games"
          value={fmtInt(meta.games_tracked)}
          sub={run ? `${fmtInt(run.games_with_series)} have a player-count series` : undefined}
        />
        <StatTile label="Scored" value={run ? fmtInt(run.games_scored) : '–'} sub="enough data for a growth figure" />
        <StatTile
          label="Market index"
          value={fmtPct(change)}
          sub={change == null ? 'needs 8 unbroken days of list snapshots' : 'over 7 days, same games both days'}
        />
        <StatTile
          label="Followed hourly"
          value={health.data ? fmtInt(health.data.tiers.hot ?? 0) : '–'}
          sub={health.data ? `${fmtInt(health.data.tiers.warm ?? 0)} more at daily resolution` : undefined}
        />
      </div>

      <div className="flex flex-wrap gap-4">
        <Card className="flex min-w-[420px] flex-[2] flex-col gap-3">
          <div className="flex items-center gap-2">
            <h2 className="t-h3 flex-1 text-ink">Market index</h2>
            <EvidenceChip level="derived" />
          </div>
          <p className="t-small text-ink-3">
            Change among games present on both days, chained from 100. It is used to tell a game's own growth from a
            tide that lifts every game.
          </p>
          {points.length >= 2 ? (
            <LineChart
              series={[{ name: 'Market index', colour: ACCENT, points }]}
              ariaLabel="Market index by day"
              area
              fromZero={false}
              height={220}
              valueFormat={(v) => v.toFixed(1)}
            />
          ) : (
            <p className="t-small py-8 text-center text-ink-3">
              Not enough list snapshots yet. The index needs the top list at the same hour on two days in a row.
            </p>
          )}
        </Card>

        <Card className="flex min-w-[300px] flex-1 flex-col gap-2.5">
          <h2 className="t-h3 text-ink">How far to trust this</h2>
          {(['observed', 'derived', 'inferred', 'hypothesis'] as const).map((level) => (
            <div key={level} className="flex gap-2.5">
              <span className="w-[84px] shrink-0">
                <EvidenceChip level={level} />
              </span>
              <span className="t-small text-ink-2">{EVIDENCE_HELP[level]}</span>
            </div>
          ))}
          <ul className="t-small mt-1 flex list-disc flex-col gap-1 pl-4 text-ink-3">
            {meta.limitations.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </Card>
      </div>

      <div>
        <h2 className="t-h2 text-ink">Categories</h2>
        <p className="t-small text-ink-3">Each label describes the recent past. It is not a forecast.</p>
      </div>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(260px,1fr))] gap-4">
        {categories.map((category) => (
          <CategoryCard key={category.key} category={category} />
        ))}
      </div>
    </>
  )
}
