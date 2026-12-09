import { useState } from 'react'
import { Link } from 'react-router'

import { api } from '../api/client'
import type { Prediction } from '../api/types'
import { PredictionResult } from '../components/GameplayPanels'
import { Empty, ErrorBox, EvidenceChip, Loading, PageHeader, StatTile } from '../components/ui'
import { fmtDate, fmtInt, fmtShare } from '../lib/format'
import { useAction } from '../lib/useAction'
import { useApi } from '../lib/useApi'

const HEAD = 't-label px-3 py-2.5 whitespace-nowrap text-ink-3'

/** What was learned from a prediction that has been settled. Free text, always opinion. */
function Lesson({ p, onChanged }: { p: Prediction; onChanged: () => void }) {
  const action = useAction(onChanged)
  const [text, setText] = useState(p.lesson ?? '')
  if (p.status === 'open') return <span className="t-small text-ink-3">after it is checked</span>
  const dirty = text !== (p.lesson ?? '')
  return (
    <span className="flex items-center gap-2">
      <input
        aria-label={`Lesson for prediction ${p.prediction_id}`}
        value={text}
        maxLength={2000}
        onChange={(event) => setText(event.target.value)}
        placeholder="What did this teach you?"
        className="t-small w-56 rounded-md border border-line-strong bg-surface px-2 py-1 text-ink placeholder:text-ink-3"
      />
      {dirty ? (
        <button
          type="button"
          className="t-small font-medium text-accent hover:underline"
          disabled={action.busy}
          onClick={() => action.run(() => api.setLesson(p.prediction_id, text.trim() || null))}
        >
          Save
        </button>
      ) : null}
      {action.error ? <span className="t-small text-down">{action.error}</span> : null}
    </span>
  )
}

export function JournalPage() {
  const journal = useApi(() => api.journal(), [])
  if (journal.error) return <ErrorBox error={journal.error} onRetry={journal.reload} />
  if (!journal.data) return <Loading what="Loading the journal" />
  const { summary: s, predictions } = journal.data
  const growPct = Math.round((journal.data.grow_ratio - 1) * 100)

  return (
    <>
      <PageHeader
        title="Journal"
        sub="Games to watch: calls you made before the outcome was known, and how they turned out."
      />

      <div className="flex flex-wrap gap-4">
        <StatTile label="Open" value={fmtInt(s.open)} sub="waiting for their due date" />
        <StatTile
          label="Your hit rate"
          value={fmtShare(s.hit_rate)}
          sub={s.checked ? `right on ${s.correct} of ${s.checked} checked` : 'nothing checked yet'}
        />
        <StatTile
          label="The method, same calls"
          value={fmtShare(s.method_hit_rate)}
          sub={
            s.method_checked
              ? `its momentum score was right on ${s.method_correct} of ${s.method_checked}`
              : 'needs checked predictions on scored games'
          }
        />
        <StatTile label="Could not be checked" value={fmtInt(s.unresolvable)} sub="the game had no data when due" />
      </div>

      <div className="flex gap-3 rounded-lg bg-accent-subtle px-4 py-3">
        <span className="shrink-0">
          <EvidenceChip level="opinion" />
        </span>
        <p className="t-body text-ink">
          A call is "grow" if players end {growPct} % or more above where they started, "fall" if {growPct} % or more
          below, "hold" otherwise. Start and end are three-day averages on the same weekdays. A handful of checked
          calls proves nothing either way: the hit rates only start to mean something after dozens.
        </p>
      </div>

      {predictions.length === 0 ? (
        <Empty>No predictions yet. Open a game and record what you expect it to do.</Empty>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-line bg-surface">
          <table className="w-full border-collapse text-left">
            <thead className="bg-subtle">
              <tr>
                <th className={`${HEAD} pl-5`}>Made</th>
                <th className={HEAD}>Game</th>
                <th className={HEAD}>Your call</th>
                <th className={HEAD}>Outcome</th>
                <th className={HEAD}>Method said</th>
                <th className={HEAD}>Why</th>
                <th className={`${HEAD} pr-5`}>Lesson</th>
              </tr>
            </thead>
            <tbody>
              {predictions.map((p) => (
                <tr key={p.prediction_id} className="border-t border-line align-top">
                  <td className="t-small py-3 pr-3 pl-5 whitespace-nowrap text-ink-2">{fmtDate(p.made_at)}</td>
                  <td className="px-3 py-3">
                    <Link to={`/games/${p.game_id}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
                      {p.game_name ?? `Game ${p.game_id}`}
                    </Link>
                    <span className="t-small block text-ink-3">from {fmtInt(p.baseline_players)} players</span>
                  </td>
                  <td className="t-body px-3 py-3 whitespace-nowrap text-ink">
                    {p.expect} in {p.horizon_days} days
                  </td>
                  <td className="px-3 py-3">
                    <PredictionResult p={p} />
                  </td>
                  <td className="t-small px-3 py-3 text-ink-2">{p.method_call ?? 'no score'}</td>
                  <td className="t-small max-w-xs px-3 py-3 text-ink-2">{p.reasoning}</td>
                  <td className="py-3 pr-5 pl-3">
                    <Lesson key={`${p.prediction_id}:${p.lesson ?? ''}`} p={p} onChanged={journal.reload} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
