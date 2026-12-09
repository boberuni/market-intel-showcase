import { api } from '../api/client'
import { Card, ErrorBox, Loading, PageHeader, StatTile, Tag } from '../components/ui'
import { fmtDateTime, fmtInt } from '../lib/format'
import { useApi } from '../lib/useApi'

const JOB_HELP: Record<string, string> = {
  charts: 'Roblox chart positions',
  rising: 'Rising and falling lists',
  top: 'Top 1,000 by players',
  tiering: 'Decide how closely each game is followed',
  hot_history: 'Hourly history of closely followed games',
  warm_history: 'Daily history of the next tier',
  stats: 'Visits, favourites, likes',
  changes: 'Update events',
  search: 'Keyword sweeps',
}

/** How much of today's request allowance is spent. Colour follows how close it is to the ceiling. */
function BudgetMeter({ used, ceiling }: { used: number; ceiling: number }) {
  const share = ceiling > 0 ? Math.min(used / ceiling, 1) : 0
  const tone = share >= 0.95 ? 'bg-down' : share >= 0.8 ? 'bg-warn' : 'bg-accent'
  return (
    <div
      className="h-2 w-full overflow-hidden rounded-full bg-accent-subtle"
      role="meter"
      aria-valuemin={0}
      aria-valuemax={ceiling}
      aria-valuenow={used}
      aria-label="Requests used today"
    >
      <div className={`h-full rounded-full ${tone}`} style={{ width: `${share * 100}%` }} />
    </div>
  )
}

export function HealthPage() {
  const health = useApi(() => api.health(), [])
  if (health.error) return <ErrorBox error={health.error} onRetry={health.reload} />
  if (!health.data) return <Loading what="Loading the health report" />
  const h = health.data
  const errors = Object.entries(h.errors_24h)
  const errorCount = errors.reduce((sum, [, n]) => sum + n, 0)

  return (
    <>
      <PageHeader
        title="Health"
        sub={`Is collection working, and how complete is the data? The same report as \`mi health\`, as of ${fmtDateTime(h.now)}.`}
      />

      {h.problems.length === 0 ? (
        <div className="rounded-xl border border-up/30 bg-up-subtle p-5" role="status">
          <p className="t-h3 text-up">No problems found</p>
          <p className="t-body mt-1 text-ink-2">Every job ran on time, and the newest backup restores cleanly.</p>
        </div>
      ) : (
        <div className="rounded-xl border border-warn/30 bg-warn-subtle p-5" role="alert">
          <p className="t-h3 text-warn">
            {h.problems.length} {h.problems.length === 1 ? 'thing needs' : 'things need'} attention
          </p>
          <ul className="t-body mt-2 flex list-disc flex-col gap-1 pl-5 text-ink-2">
            {h.problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="flex flex-wrap gap-4">
        <StatTile label="Games known" value={fmtInt(h.games_total)} sub={`${fmtInt(h.series_rows)} stored player-count buckets`} />
        <StatTile
          label="Followed"
          value={fmtInt((h.tiers.hot ?? 0) + (h.tiers.warm ?? 0))}
          sub={`${fmtInt(h.tiers.hot ?? 0)} hourly, ${fmtInt(h.tiers.warm ?? 0)} daily, ${fmtInt(h.tiers.cold ?? 0)} lists only`}
        />
        <StatTile
          label="Requests, last 24 h"
          value={fmtInt(h.fetches_24h)}
          sub={errorCount ? `${errorCount} failed` : 'none failed'}
        />
        <StatTile
          label="Last backup"
          value={h.last_backup ? (h.last_backup_verified ? 'Verified' : 'Not verified') : 'None'}
          sub={h.last_backup ?? 'run `mi backup create`'}
        />
      </div>

      <div className="flex flex-wrap gap-4">
        <Card className="flex min-w-[320px] flex-1 flex-col gap-3">
          <h2 className="t-h3 text-ink">Request budget today</h2>
          <p className="t-metric text-ink">
            {fmtInt(h.budget_used)} <span className="t-body font-normal text-ink-3">of {fmtInt(h.budget_ceiling)}</span>
          </p>
          <BudgetMeter used={h.budget_used} ceiling={h.budget_ceiling} />
          <p className="t-small text-ink-3">
            The ceiling is this tool's own limit, set below the provider's daily allowance.
            {h.budget_reserved ? ` ${h.budget_reserved} request(s) are reserved but not settled.` : ''}
            {h.budget_provider_used != null ? ` The provider's own count is ${fmtInt(h.budget_provider_used)}.` : ''}
          </p>
        </Card>

        <Card className="flex min-w-[320px] flex-1 flex-col gap-2">
          <h2 className="t-h3 text-ink">Coverage</h2>
          <dl className="t-small flex flex-col">
            {Object.entries(h.hot_hours_7d).map(([bucket, games]) => (
              <div key={bucket} className="flex gap-3 border-t border-line py-1.5 first:border-t-0">
                <dt className="flex-1 text-ink-2">Hourly games with {bucket} hours of the last week</dt>
                <dd className="font-medium text-ink tabular-nums">{fmtInt(games)}</dd>
              </div>
            ))}
            <div className="flex gap-3 border-t border-line py-1.5">
              <dt className="flex-1 text-ink-2">Followed games whose history is overdue</dt>
              <dd className="font-medium text-ink tabular-nums">{fmtInt(h.stale_coverage)}</dd>
            </div>
            <div className="flex gap-3 border-t border-line py-1.5">
              <dt className="flex-1 text-ink-2">Gaps that can never be filled (outage longer than the provider keeps)</dt>
              <dd className="font-medium text-ink tabular-nums">{fmtInt(h.permanent_gaps)}</dd>
            </div>
            <div className="flex gap-3 border-t border-line py-1.5">
              <dt className="flex-1 text-ink-2">Hours without a chart snapshot, last 24 h</dt>
              <dd className="font-medium text-ink tabular-nums">{fmtInt(h.chart_hours_missing_24h)}</dd>
            </div>
          </dl>
        </Card>
      </div>

      <div className="overflow-x-auto rounded-xl border border-line bg-surface">
        <table className="w-full border-collapse text-left">
          <thead className="bg-subtle">
            <tr>
              {['Job', 'What it collects', 'Last result', 'Last success', 'On time'].map((heading, i) => (
                <th key={heading} className={`t-label px-3 py-2.5 text-ink-3 ${i === 0 ? 'pl-5' : ''}`}>
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {h.jobs.map((job) => (
              <tr key={job.job} className="border-t border-line">
                <td className="t-body py-2.5 pr-3 pl-5 font-medium text-ink">{job.job}</td>
                <td className="t-small px-3 py-2.5 text-ink-2">{JOB_HELP[job.job] ?? ''}</td>
                <td className="t-small px-3 py-2.5 text-ink-2">{job.last_status ?? 'never run'}</td>
                <td className="t-small px-3 py-2.5 text-ink-2 tabular-nums">{fmtDateTime(job.last_success)}</td>
                <td className="px-3 py-2.5">{job.overdue ? <Tag tone="warn">overdue</Tag> : <Tag>on time</Tag>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="t-small text-ink-3">
        Schema version {h.schema_version}. Source: {h.source}. {h.lease ? `Collector lease: ${h.lease}.` : 'No collector is running right now.'}
      </p>
    </>
  )
}
