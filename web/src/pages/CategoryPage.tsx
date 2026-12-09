import { Fragment, useState } from 'react'
import { Link, useParams } from 'react-router'

import { api, exportUrl } from '../api/client'
import type { Member } from '../api/types'
import { Explanation } from '../components/Explanation'
import { Sparkline } from '../components/Sparkline'
import {
  ButtonLink,
  Card,
  ConfidenceBadge,
  Empty,
  ErrorBox,
  EvidenceChip,
  FlagTags,
  Loading,
  PageHeader,
} from '../components/ui'
import { RANKED_BY, rankedText } from '../lib/categories'
import { useCompareList } from '../lib/compareList'
import { DAY, fmtDate, fmtInt, fmtPctFromLog, fmtSigned } from '../lib/format'
import { useMeta } from '../lib/meta'
import { useApi } from '../lib/useApi'

const HEAD = 't-label px-3 py-2.5 whitespace-nowrap text-ink-3'
const NUM = 'px-3 py-3 text-right tabular-nums'

/** All seven categories with their rules: the landing page of the Categories section. */
export function CategoriesIndex() {
  const meta = useMeta()
  if (!meta) return <Loading what="Loading categories" />
  return (
    <>
      <PageHeader
        title="Categories"
        sub="Seven rule-based lists. A game can be in more than one, and a game with too little data is in none."
      />
      <div className="grid grid-cols-[repeat(auto-fill,minmax(340px,1fr))] gap-4">
        {meta.categories.map((category) => (
          <Card key={category.key} className="flex flex-col gap-2">
            <h2 className="t-h3 text-ink">
              <Link to={`/categories/${category.key}`} className="hover:text-accent hover:underline">
                {category.title}
              </Link>
            </h2>
            <p className="t-small text-ink-3">
              {category.listed} listed of {category.eligible} eligible
            </p>
            <p className="t-small text-ink-2">{category.rule}</p>
            <Link to={`/categories/${category.key}`} className="t-small mt-auto font-medium text-accent hover:underline">
              Open list
            </Link>
          </Card>
        ))}
      </div>
    </>
  )
}

function MemberRow({
  member,
  categoryKey,
  open,
  onToggle,
  showRankedColumn,
}: {
  member: Member
  categoryKey: string
  open: boolean
  onToggle: () => void
  showRankedColumn: boolean
}) {
  const compare = useCompareList()
  const id = member.game.game_id
  const panelId = `why-${id}`
  return (
    <Fragment>
      <tr className={`border-t border-line align-middle ${open ? 'bg-app' : ''}`}>
        <td className="t-body py-3 pr-1 pl-5 text-ink-3 tabular-nums">{member.rank}</td>
        <td className="px-3 py-3">
          <Link to={`/games/${id}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
            {member.game.name ?? `Game ${id}`}
          </Link>
          <p className="t-small text-ink-3">{member.game.genre ?? 'Genre unknown'}</p>
        </td>
        <td className={`${NUM} text-ink`}>{fmtInt(member.recent_mean)}</td>
        {showRankedColumn ? <td className={`${NUM} font-medium text-ink`}>{rankedText(categoryKey, member)}</td> : null}
        <td className={`${NUM} ${showRankedColumn ? 'text-ink-2' : 'font-medium text-ink'}`}>{fmtSigned(member.growth)}</td>
        <td className={`${NUM} text-ink-2`}>{fmtSigned(member.growth_relative)}</td>
        <td className={`${NUM} text-ink-2`}>{fmtPctFromLog(member.slope14)}</td>
        <td className="px-3 py-3">
          <Sparkline values={member.spark} />
        </td>
        <td className="px-3 py-3">
          <ConfidenceBadge level={member.confidence} />
        </td>
        <td className="px-3 py-3">
          <FlagTags labels={member.labels} />
        </td>
        <td className="py-3 pr-5 pl-3 text-right">
          <button
            type="button"
            className="t-small font-medium whitespace-nowrap text-accent hover:underline"
            aria-expanded={open}
            aria-controls={panelId}
            onClick={onToggle}
          >
            {open ? 'Hide why' : 'Show why'}
          </button>
        </td>
      </tr>
      {open ? (
        <tr className="bg-app" id={panelId}>
          <td />
          <td colSpan={showRankedColumn ? 10 : 9} className="px-3 pt-1 pb-4">
            <p className="t-label mb-2.5 text-ink-3">Why it is listed</p>
            <Explanation lines={member.explanation} />
            <div className="t-small mt-3 flex gap-4 font-medium">
              <Link to={`/games/${id}`} className="text-accent hover:underline">
                Open game page
              </Link>
              {compare.has(id) ? (
                <Link to="/compare" className="text-accent hover:underline">
                  In compare list
                </Link>
              ) : (
                <button
                  type="button"
                  className="text-accent hover:underline disabled:text-ink-3 disabled:no-underline"
                  disabled={compare.full}
                  onClick={() => compare.add(id)}
                >
                  {compare.full ? 'Compare list is full' : 'Add to compare'}
                </button>
              )}
            </div>
          </td>
        </tr>
      ) : null}
    </Fragment>
  )
}

export function CategoryPage() {
  const { key = '' } = useParams()
  const meta = useMeta()
  const category = useApi(() => api.category(key), [key])
  // Which rows are open. `undefined` means "nothing chosen yet": the first row starts open.
  const [open, setOpen] = useState<Record<string, number[] | undefined>>({})

  if (category.error) return <ErrorBox error={category.error} onRetry={category.reload} />
  if (!category.data || category.data.key !== key) return <Loading what="Loading the list" />

  const data = category.data
  const opened = open[key] ?? data.members.slice(0, 1).map((m) => m.game.game_id)
  const toggle = (id: number) =>
    setOpen({ ...open, [key]: opened.includes(id) ? opened.filter((x) => x !== id) : [...opened, id] })
  const ranked = RANKED_BY[key]
  // Some categories rank by a number the table already shows in its own column.
  const showRankedColumn = Boolean(ranked) && !['rapid_breakout', 'resurgence', 'established', 'sustained_growth', 'declining'].includes(key)
  const anchor = meta?.score_run?.anchor_day

  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Categories', to: '/categories' }, { label: data.title }]}
        title={data.title}
        actions={
          <>
            <ButtonLink href={exportUrl.categoryCsv(key)} download>
              Export CSV
            </ButtonLink>
            <ButtonLink href={exportUrl.categoryMarkdown(key)} download>
              Export Markdown
            </ButtonLink>
          </>
        }
      />

      <div className="flex gap-3 rounded-lg bg-accent-subtle px-4 py-3">
        <span className="shrink-0">
          <EvidenceChip level="hypothesis" />
        </span>
        <div>
          <p className="t-body text-ink">Rule: {data.rule}</p>
          <p className="t-small text-ink-2">
            {data.listed} listed of {data.eligible} eligible, {data.tracked} tracked.
            {anchor ? ` Windows end on ${fmtDate(anchor - DAY)}.` : ''}
            {ranked ? ` Ranked by "${ranked.header}". ${ranked.help}` : ''}
          </p>
        </div>
      </div>

      {data.members.length === 0 ? (
        <Empty>
          No tracked game meets this rule right now. {data.eligible} had enough data to be checked.
        </Empty>
      ) : (
        <div className={`overflow-x-auto rounded-xl border border-line bg-surface ${category.loading ? 'opacity-60' : ''}`}>
          <table className="w-full border-collapse text-left">
            <thead className="bg-subtle">
              <tr>
                <th className={`${HEAD} pr-1 pl-5`}>#</th>
                <th className={HEAD}>Game</th>
                <th className={`${HEAD} text-right`}>Players</th>
                {showRankedColumn && ranked ? (
                  <th className={`${HEAD} text-right`} title={ranked.help}>
                    {ranked.header}
                  </th>
                ) : null}
                <th className={`${HEAD} text-right`} title="Damped growth: the last 3 days against the same weekdays a week earlier.">
                  Growth G
                </th>
                <th className={`${HEAD} text-right`} title="Growth G minus the market's own growth over the same windows.">
                  vs market
                </th>
                <th className={`${HEAD} text-right`} title="Typical day-to-day change over 14 days.">
                  Trend / day
                </th>
                <th className={HEAD}>Last 14 days</th>
                <th className={HEAD}>Confidence</th>
                <th className={HEAD}>Flags</th>
                <th className={`${HEAD} pr-5`}>
                  <span className="sr-only">Explanation</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.members.map((member) => (
                <MemberRow
                  key={member.game.game_id}
                  member={member}
                  categoryKey={key}
                  open={opened.includes(member.game.game_id)}
                  onToggle={() => toggle(member.game.game_id)}
                  showRankedColumn={showRankedColumn}
                />
              ))}
            </tbody>
          </table>
          <p className="t-small border-t border-line px-5 py-3 text-ink-3">
            Showing {data.members.length} of {data.listed}. A game with too little data is absent from the list, not
            placed last.
          </p>
        </div>
      )}
    </>
  )
}
