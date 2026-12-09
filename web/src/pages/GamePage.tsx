import { useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router'

import { api, exportUrl } from '../api/client'
import type { Evidence, GameDetail } from '../api/types'
import { Explanation } from '../components/Explanation'
import { CountCard, NotesCard, PredictionCard, TagsCard } from '../components/GameplayPanels'
import { LineChart, type ChartBand } from '../components/LineChart'
import {
  Button,
  ButtonLink,
  Card,
  ErrorBox,
  EvidenceChip,
  FlagTags,
  Loading,
  PageHeader,
  Segmented,
  StatTile,
  Tag,
} from '../components/ui'
import { useCompareList } from '../lib/compareList'
import { DAY, fmtCompact, fmtDate, fmtInt, fmtPct, fmtPctFromLog, fmtShare, fmtSigned, TIER_TEXT } from '../lib/format'
import { useMeta } from '../lib/meta'
import { withGaps } from '../lib/series'
import { useApi } from '../lib/useApi'

const ACCENT = '#4338ca'
const HOUR = 3600

/** Read one number out of the stored score components (they arrive as untyped JSON). */
function num(components: Record<string, unknown> | undefined, key: string): number | null {
  const value = components?.[key]
  return typeof value === 'number' ? value : null
}

function Fact({ label, value, level }: { label: string; value: ReactNode; level?: Evidence }) {
  return (
    <div className="flex items-center gap-3 border-t border-line py-2 first:border-t-0">
      <dt className="t-small flex-1 text-ink-2">{label}</dt>
      <dd className="t-small font-medium text-ink tabular-nums">{value}</dd>
      <span className="w-[84px] shrink-0 text-right">{level ? <EvidenceChip level={level} /> : null}</span>
    </div>
  )
}

function subtitle(d: GameDetail): string {
  const parts = [`Place ${d.game.place_id ?? 'unknown'}`]
  if (d.creator_name) parts.push(`by ${d.creator_name}${d.creator_type ? ` (${d.creator_type.toLowerCase()})` : ''}`)
  if (d.created_on_roblox) parts.push(`created ${fmtDate(d.created_on_roblox)}`)
  if (d.updated_on_roblox) parts.push(`last update ${fmtDate(d.updated_on_roblox)}`)
  parts.push(`first seen ${fmtDate(d.first_discovered_at)}`)
  return parts.join('  ·  ')
}

export function GamePage() {
  const id = Number(useParams().id)
  const meta = useMeta()
  const compare = useCompareList()
  const [resolution, setResolution] = useState<'day' | 'hour'>('day')
  const [days, setDays] = useState(30)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<Error>()

  const detail = useApi(() => api.game(id), [id])
  const taxonomy = useApi(() => api.taxonomy(), [])
  const series = useApi(() => api.series(id, resolution, days), [id, resolution, days])

  if (!Number.isInteger(id)) return <ErrorBox error={new Error('That is not a game id.')} />
  if (detail.error) return <ErrorBox error={detail.error} onRetry={detail.reload} />
  if (!detail.data || detail.data.game.game_id !== id) return <Loading what="Loading the game" />

  const d = detail.data
  const c = d.score?.components
  const name = d.game.name ?? `Game ${id}`
  const recent = num(c, 'recent_mean')
  const baseline = num(c, 'baseline_mean')
  const growth = num(c, 'growth')
  const slope = num(c, 'slope14')
  const upDays = num(c, 'up_days')
  const changes = num(c, 'day_changes')
  const pairs = num(c, 'matched_pairs')
  const possible = num(c, 'matched_possible')
  const hasSeries = (series.data?.points.length ?? 0) > 0

  // The two windows growth is measured between, drawn behind the line.
  const anchor = meta?.score_run?.anchor_day
  const bands: ChartBand[] =
    anchor && growth != null
      ? [
          { from: (anchor - 10 * DAY) * 1000, to: (anchor - 7 * DAY) * 1000, label: 'Baseline (B)', colour: '#667085' },
          { from: (anchor - 3 * DAY) * 1000, to: anchor * 1000, label: 'Recent (R)', colour: ACCENT },
        ]
      : []

  const toggleWatch = async () => {
    setBusy(true)
    setActionError(undefined)
    try {
      await (d.watch ? api.unwatch(id) : api.watch(id, null))
      detail.reload()
    } catch (reason) {
      setActionError(reason instanceof Error ? reason : new Error(String(reason)))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Search', to: '/search' }, { label: name }]}
        title={name}
        sub={<span className="t-small text-ink-3">{subtitle(d)}</span>}
        tags={
          <>
            {d.game.genre ? <Tag>{d.game.genre}</Tag> : null}
            <Tag tone="accent">{TIER_TEXT[d.game.tier] ?? d.game.tier}</Tag>
            {d.score ? <FlagTags labels={d.score.labels} /> : null}
          </>
        }
        actions={
          <>
            <ButtonLink href={exportUrl.gameCsv(id, resolution, days)} download>
              Export CSV
            </ButtonLink>
            {compare.has(id) ? (
              <ButtonLink href="/compare">In compare list</ButtonLink>
            ) : (
              <Button onClick={() => compare.add(id)} disabled={compare.full}>
                Add to compare
              </Button>
            )}
            <Button kind={d.watch ? 'secondary' : 'primary'} onClick={toggleWatch} disabled={busy}>
              {d.watch ? 'Stop watching' : 'Watch'}
            </Button>
          </>
        }
      />
      {actionError ? <ErrorBox error={actionError} /> : null}

      {d.score ? (
        <div className="flex flex-wrap gap-4">
          <StatTile
            label="Players, last 3 days"
            value={fmtInt(recent)}
            sub={baseline != null ? `${fmtInt(baseline)} on the same weekdays a week earlier` : 'no earlier week to compare with'}
          />
          <StatTile
            label="Growth G"
            value={fmtSigned(growth)}
            sub={
              growth != null && recent != null && baseline != null && baseline > 0
                ? `plain change ${fmtPct(recent / baseline - 1)}, vs market ${fmtSigned(num(c, 'growth_relative'))}`
                : 'not enough matched data for a growth figure'
            }
          />
          <StatTile
            label="14-day trend"
            value={slope != null ? `${fmtPctFromLog(slope)} / day` : '–'}
            sub={upDays != null && changes != null ? `up on ${upDays} of ${changes} days` : 'needs 14 valid days'}
          />
          <StatTile
            label="Confidence"
            value={d.score.confidence.charAt(0).toUpperCase() + d.score.confidence.slice(1)}
            sub={`${pairs ?? 0} of ${possible ?? 0} ${d.score.basis === 'hour' ? 'hours' : 'days'} matched, ${d.score.valid_days} valid days`}
          />
        </div>
      ) : (
        <p className="t-body rounded-lg bg-subtle px-4 py-3 text-ink-2">
          This game has no scores. It is seen in lists but not followed closely enough to hold a player-count series.
          Watch it to have it followed hourly.
        </p>
      )}

      <div className="flex flex-wrap items-stretch gap-4">
        <Card className="flex min-w-[460px] flex-[2] flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="t-h3 flex-1 text-ink">Players</h2>
            <EvidenceChip level={resolution === 'day' && series.data?.basis === 'hour' ? 'derived' : 'observed'} />
            <Segmented
              label="Resolution"
              value={resolution}
              onChange={setResolution}
              options={[
                { value: 'day', label: 'Daily' },
                { value: 'hour', label: 'Hourly' },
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
          {series.error ? (
            <ErrorBox error={series.error} onRetry={series.reload} />
          ) : !series.data ? (
            <Loading what="Loading the series" />
          ) : !hasSeries ? (
            <p className="t-small py-10 text-center text-ink-3">
              No {resolution === 'hour' ? 'hourly' : 'daily'} readings are held for this game in this period.
            </p>
          ) : (
            <div className={series.loading ? 'opacity-60' : ''}>
              <LineChart
                series={[
                  {
                    name: resolution === 'hour' ? 'Players (hourly average)' : 'Players (daily average)',
                    colour: ACCENT,
                    points: withGaps(series.data.points, resolution === 'hour' ? HOUR : DAY),
                  },
                ]}
                bands={bands}
                hourly={resolution === 'hour'}
                ariaLabel={`Players of ${name} over the last ${days} days`}
              />
            </div>
          )}
          <p className="t-small text-ink-3">
            Gaps in the line are hours or days with no reading. They are never drawn as zero.
            {bands.length ? ' The shaded bands are the two windows growth is measured between.' : ''}
            {resolution === 'day' && series.data?.basis === 'day' ? " These are the provider's own daily averages." : ''}
          </p>
        </Card>

        <Card className="flex min-w-[320px] flex-1 flex-col gap-3">
          <h2 className="t-h3 text-ink">Why it is listed</h2>
          {d.memberships.length === 0 ? (
            <p className="t-small text-ink-3">
              This game is in no category right now. That means it meets none of the rules, or has too little data to
              be checked. It does not mean it is doing badly.
            </p>
          ) : (
            d.memberships.map((m) => (
              <div key={m.category} className="flex flex-col gap-2.5">
                <div className="flex items-baseline gap-2">
                  <Link to={`/categories/${m.category}`} className="t-body flex-1 font-medium text-ink hover:text-accent hover:underline">
                    {m.title}
                  </Link>
                  <span className="t-small text-ink-3">
                    rank {m.rank} of {m.listed}
                  </span>
                </div>
                <Explanation lines={m.explanation} size="small" />
              </div>
            ))
          )}
        </Card>
      </div>

      <div className="flex flex-wrap gap-4">
        <Card className="min-w-[320px] flex-1">
          <h2 className="t-h3 mb-1 text-ink">Counters</h2>
          <dl>
            <Fact label="Players right now" value={fmtInt(d.stats.players_now)} level="observed" />
            <Fact label="Visits" value={fmtInt(d.stats.visits)} level="observed" />
            <Fact label="Favourites" value={fmtInt(d.stats.favourites)} level="observed" />
            <Fact label="Likes" value={d.stats.likes_percent != null ? `${d.stats.likes_percent.toFixed(0)} %` : '–'} level="observed" />
            <Fact
              label="All-time peak (since the provider began tracking)"
              value={d.stats.all_time_peak != null ? `${fmtInt(d.stats.all_time_peak)} on ${fmtDate(d.stats.all_time_peak_on)}` : '–'}
              level="observed"
            />
            <Fact
              label="Average session"
              value={num(c, 'session_minutes') != null ? `about ${fmtInt(num(c, 'session_minutes'))} minutes` : '–'}
              level="inferred"
            />
            <Fact label="Visits per day" value={fmtCompact(num(c, 'visits_per_day'))} level="derived" />
            {d.planted_pattern ? <Fact label="Planted pattern (demo data only)" value={d.planted_pattern.replace('_', ' ')} /> : null}
          </dl>
        </Card>

        <Card className="min-w-[320px] flex-1">
          <h2 className="t-h3 mb-1 text-ink">Score components</h2>
          {d.score ? (
            <dl>
              <Fact label="Resolution" value={d.score.basis === 'hour' ? 'hourly' : 'daily only'} level="observed" />
              <Fact label="Valid days held" value={d.score.valid_days} level="derived" />
              <Fact label="Matched share of time slots" value={fmtShare(num(c, 'matched_share'))} level="derived" />
              <Fact label="Acceleration" value={fmtSigned(num(c, 'acceleration'), 3)} level="derived" />
              <Fact label="Days the rise has held" value={num(c, 'held_days') ?? '–'} level="derived" />
              <Fact label="28-day trend" value={num(c, 'slope28') != null ? `${fmtPctFromLog(num(c, 'slope28'), 1)} / day` : '–'} level="derived" />
              <Fact label="Early signal E" value={fmtSigned(num(c, 'early_signal'))} level="derived" />
              <Fact
                label="Spike check"
                value={c?.spike === true ? 'spike found' : c?.spike === false ? 'no spike' : 'not enough history'}
                level="hypothesis"
              />
              <Fact label="Update bump" value={c?.update_bump === true ? 'yes' : 'no'} level="hypothesis" />
              <Fact label="Momentum score" value={fmtSigned(num(c, 'momentum'))} level="hypothesis" />
            </dl>
          ) : (
            <p className="t-small text-ink-3">No score has been computed for this game.</p>
          )}
        </Card>
      </div>

      {/* The owner's own records. Everything above is collected or computed; this is judgment. */}
      <div className="flex flex-wrap items-stretch gap-4">
        <CountCard key={`${id}:${d.count.marked_at}`} gameId={id} count={d.count} onChanged={detail.reload} />
        <TagsCard gameId={id} tags={d.tags} taxonomy={taxonomy.data} onChanged={detail.reload} />
        <NotesCard gameId={id} notes={d.notes} onChanged={detail.reload} />
        <PredictionCard gameId={id} predictions={d.predictions} onChanged={detail.reload} />
      </div>
    </>
  )
}
