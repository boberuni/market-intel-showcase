/**
 * The owner's side of a game page: tags to confirm or reject, notes from playing it, and
 * predictions about it. These are the only places in the dashboard that write anything, and
 * everything written here is the owner's own record, never a collected value.
 */
import { useState } from 'react'
import { Link } from 'react-router'

import { api } from '../api/client'
import type { CountTrust, Expect, GameTag, PlayNote, Prediction, Taxonomy } from '../api/types'
import { fmtDate, fmtInt, fmtPct, fmtShare } from '../lib/format'
import { useAction } from '../lib/useAction'
import { Button, Card, EvidenceChip, Tag } from './ui'

const ORIGIN_TEXT: Record<string, string> = {
  vendor: "provider's genre",
  keyword: 'word in the name',
  play_note: 'your play note',
  ai: 'AI suggestion',
}

const FIELD = 't-small rounded-md border border-line-strong bg-surface px-2 py-1 text-ink placeholder:text-ink-3'
const LINK = 't-small font-medium text-accent hover:underline disabled:text-ink-3 disabled:no-underline'

function why(tag: GameTag): string {
  if (tag.sources.length === 0) return 'added by you'
  return tag.sources.map((s) => `${ORIGIN_TEXT[s.origin] ?? s.origin}: ${s.reason}`).join('; ')
}

// --------------------------------------------------------------------------- tags

export function TagsCard({
  gameId,
  tags,
  taxonomy,
  onChanged,
}: {
  gameId: number
  tags: GameTag[]
  taxonomy: Taxonomy | undefined
  onChanged: () => void
}) {
  const action = useAction(onChanged)
  const [adding, setAdding] = useState('')
  const decide = (term: string, decision: 'accepted' | 'rejected' | null) => action.run(() => api.decideTag(gameId, term, decision))

  const applied = tags.filter((t) => t.status === 'applied')
  const proposed = tags.filter((t) => t.status === 'proposed')
  const rejected = tags.filter((t) => t.status === 'rejected')
  const present = new Set(tags.map((t) => t.term))

  return (
    <Card className="flex min-w-[440px] flex-1 flex-col gap-3">
      <div>
        <h2 className="t-h3 text-ink">Gameplay tags</h2>
        <p className="t-small text-ink-3">What kind of game this is. Suggestions come from its name and genre; you decide.</p>
      </div>

      {applied.length === 0 && proposed.length === 0 ? (
        <p className="t-small text-ink-3">Nothing suggests a tag for this game yet. A name alone often says nothing.</p>
      ) : null}

      {applied.length ? (
        <ul className="flex flex-col">
          {applied.map((tag) => (
            <li key={tag.term} className="flex items-center gap-2 border-t border-line py-2 first:border-t-0">
              <span className="min-w-0 flex-1">
                <Link to={`/tags/${tag.term}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
                  {tag.label}
                </Link>
                <span className="t-small block text-ink-3">
                  {tag.facet_title} · {why(tag)}
                </span>
              </span>
              {tag.decision === 'accepted' ? <Tag tone="accent">confirmed</Tag> : <EvidenceChip level={tag.evidence} />}
              {tag.decision === 'accepted' ? null : (
                <button type="button" className={LINK} disabled={action.busy} onClick={() => decide(tag.term, 'accepted')}>
                  Confirm
                </button>
              )}
              <button type="button" className={LINK} disabled={action.busy} onClick={() => decide(tag.term, 'rejected')}>
                Reject
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      {proposed.length ? (
        <div>
          <p className="t-label mb-1 text-ink-3">Proposed by AI (not applied until you accept)</p>
          <ul className="flex flex-col">
            {proposed.map((tag) => (
              <li key={tag.term} className="flex items-center gap-2 border-t border-line py-2 first:border-t-0">
                <span className="min-w-0 flex-1">
                  <span className="t-body font-medium text-ink">{tag.label}</span>
                  <span className="t-small block text-ink-3">{tag.sources.map((s) => s.reason).join('; ')}</span>
                </span>
                <EvidenceChip level="opinion" />
                <button type="button" className={LINK} disabled={action.busy} onClick={() => decide(tag.term, 'accepted')}>
                  Accept
                </button>
                <button type="button" className={LINK} disabled={action.busy} onClick={() => decide(tag.term, 'rejected')}>
                  Reject
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {rejected.length ? (
        <p className="t-small text-ink-3">
          Rejected:{' '}
          {rejected.map((tag, i) => (
            <span key={tag.term}>
              {i > 0 ? ', ' : ''}
              {tag.label}{' '}
              <button type="button" className={LINK} disabled={action.busy} onClick={() => decide(tag.term, null)}>
                undo
              </button>
            </span>
          ))}
        </p>
      ) : null}

      <div className="mt-auto flex items-center gap-2">
        <select
          aria-label="Add a tag"
          value={adding}
          onChange={(event) => setAdding(event.target.value)}
          className={`${FIELD} min-w-0 flex-1`}
        >
          <option value="">Add a tag…</option>
          {taxonomy?.facets.map((facet) => (
            <optgroup key={facet.key} label={facet.title}>
              {facet.terms
                .filter((t) => !present.has(t.term))
                .map((t) => (
                  <option key={t.term} value={t.term} title={t.description}>
                    {t.label}
                  </option>
                ))}
            </optgroup>
          ))}
        </select>
        <Button
          disabled={!adding || action.busy}
          onClick={async () => {
            if (await decide(adding, 'accepted')) setAdding('')
          }}
        >
          Add
        </Button>
      </div>
      {action.error ? (
        <p className="t-small text-down" role="alert">
          {action.error}
        </p>
      ) : null}
    </Card>
  )
}

// --------------------------------------------------------------------------- player count

function countState(count: CountTrust): string {
  if (count.mark === 'distrust') return 'You do not trust this count.'
  if (count.mark === 'trust') return count.flagged ? 'It looks unusual, but you trust it.' : 'You trust this count.'
  if (count.flagged) return 'This count looks unusual.'
  if (count.reasons.length) return 'One weak sign, not enough to flag it.'
  return 'Nothing unusual found.'
}

/**
 * Is the player count made of people playing? The method's signs (a guess) and the owner's
 * own mark, which wins over the guess in both directions.
 */
export function CountCard({ gameId, count, onChanged }: { gameId: number; count: CountTrust; onChanged: () => void }) {
  const action = useAction(onChanged)
  const [note, setNote] = useState(count.note)
  const mark = (value: 'distrust' | 'trust' | null) => action.run(() => api.markCount(gameId, value, value ? note.trim() : ''))

  return (
    <Card className="flex min-w-[440px] flex-1 flex-col gap-3">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="t-h3 text-ink">Player count</h2>
          <p className="t-small text-ink-3">
            Is it made of people playing? Bots and idle players inflate a count. The check is a guess; your word wins.
          </p>
        </div>
        <Tag tone={count.set_aside ? 'warn' : 'neutral'} title="Set-aside games stay listed, but tag totals are also shown without them.">
          {count.set_aside ? 'set aside' : 'counted'}
        </Tag>
      </div>

      <div className="flex items-center gap-2">
        <p className="t-body flex-1 font-medium text-ink">{countState(count)}</p>
        {count.mark ? <Tag tone="accent">your mark</Tag> : <EvidenceChip level="hypothesis" />}
      </div>

      {count.reasons.length ? (
        <ul className="t-small flex list-disc flex-col gap-1 pl-5 text-ink-2">
          {count.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : (
        <p className="t-small text-ink-3">
          {count.swing_ratio == null
            ? `The day-and-night check needs 3 full days of hourly readings (${count.swing_days} held so far).`
            : `On a typical day its quietest hour holds ${fmtShare(count.swing_ratio)} of its busiest, as a count of real players does.`}
        </p>
      )}
      {count.flagged ? (
        <p className="t-small text-ink-3">This cannot tell bots from real players who leave an idle character running.</p>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
        <input
          aria-label="Why (optional)"
          className={`${FIELD} min-w-[160px] flex-1`}
          placeholder="Why (optional)"
          maxLength={500}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
        <button type="button" className={LINK} disabled={action.busy || count.mark === 'distrust'} onClick={() => mark('distrust')}>
          Don't trust it
        </button>
        <button type="button" className={LINK} disabled={action.busy || count.mark === 'trust'} onClick={() => mark('trust')}>
          Trust it
        </button>
        {count.mark ? (
          <button type="button" className={LINK} disabled={action.busy} onClick={() => mark(null)}>
            Clear my mark
          </button>
        ) : null}
      </div>
      <p className="t-small text-ink-3">Tag totals follow your mark the next time scores are computed.</p>
      {action.error ? (
        <p className="t-small text-down" role="alert">
          {action.error}
        </p>
      ) : null}
    </Card>
  )
}

// --------------------------------------------------------------------------- play notes

export function NotesCard({ gameId, notes, onChanged }: { gameId: number; notes: PlayNote[]; onChanged: () => void }) {
  const action = useAction(onChanged)
  const [text, setText] = useState('')
  const [rating, setRating] = useState('')
  const [minutes, setMinutes] = useState('')

  const save = async () => {
    const saved = await action.run(() =>
      api.addNote(gameId, {
        notes: text,
        rating: rating ? Number(rating) : null,
        minutes: minutes ? Number(minutes) : null,
        tags: [],
      }),
    )
    if (saved) {
      setText('')
      setRating('')
      setMinutes('')
    }
  }

  return (
    <Card className="flex min-w-[380px] flex-1 flex-col gap-3">
      <div className="flex items-start gap-2">
        <div className="flex-1">
          <h2 className="t-h3 text-ink">Play notes</h2>
          <p className="t-small text-ink-3">What you found when you played it. The one thing the data cannot tell you.</p>
        </div>
        <EvidenceChip level="opinion" />
      </div>

      {notes.length === 0 ? <p className="t-small text-ink-3">No notes yet.</p> : null}
      <ul className="flex flex-col">
        {notes.map((note) => (
          <li key={note.session_id} className="flex flex-col gap-0.5 border-t border-line py-2 first:border-t-0">
            <span className="t-small flex gap-2 text-ink-3">
              <span>{fmtDate(note.played_at)}</span>
              {note.rating ? <span>{note.rating} of 5</span> : null}
              {note.minutes != null ? <span>{note.minutes} min</span> : null}
              <button
                type="button"
                className={`${LINK} ml-auto`}
                disabled={action.busy}
                onClick={() => action.run(() => api.deleteNote(note.session_id))}
              >
                Delete
              </button>
            </span>
            <span className="t-body whitespace-pre-wrap text-ink-2">{note.notes}</span>
          </li>
        ))}
      </ul>

      <div className="mt-auto flex flex-col gap-2">
        <textarea
          aria-label="New play note"
          value={text}
          onChange={(event) => setText(event.target.value)}
          rows={3}
          maxLength={4000}
          placeholder="What is the first minute like? What made you want to keep going, or stop?"
          className={`${FIELD} w-full`}
        />
        <div className="flex items-center gap-2">
          <select aria-label="Rating" value={rating} onChange={(event) => setRating(event.target.value)} className={FIELD}>
            <option value="">No rating</option>
            {[1, 2, 3, 4, 5].map((n) => (
              <option key={n} value={n}>
                {n} of 5
              </option>
            ))}
          </select>
          <input
            aria-label="Minutes played"
            type="number"
            min={0}
            value={minutes}
            onChange={(event) => setMinutes(event.target.value)}
            placeholder="Minutes"
            className={`${FIELD} w-24`}
          />
          <span className="flex-1" />
          <Button onClick={save} disabled={!text.trim() || action.busy}>
            Save note
          </Button>
        </div>
        {action.error ? (
          <p className="t-small text-down" role="alert">
            {action.error}
          </p>
        ) : null}
      </div>
    </Card>
  )
}

// --------------------------------------------------------------------------- predictions

const EXPECT_TEXT: Record<Expect, string> = { grow: 'grow', hold: 'hold', fall: 'fall' }

/** One line saying how a prediction stands: still open, right, wrong, or impossible to check. */
export function PredictionResult({ p }: { p: Prediction }) {
  if (p.status === 'open') return <Tag>open, due {fmtDate(p.due_day)}</Tag>
  if (p.status === 'unresolvable') return <Tag tone="warn">no data to check</Tag>
  return (
    <span className="inline-flex items-center gap-1.5">
      <Tag tone={p.correct ? 'accent' : 'warn'}>{p.correct ? 'right' : 'wrong'}</Tag>
      <span className="t-small text-ink-2">
        it {p.actual === 'grow' ? 'grew' : p.actual === 'fall' ? 'fell' : 'held'} ({fmtPct((p.outcome_ratio ?? 1) - 1)})
      </span>
    </span>
  )
}

export function PredictionCard({
  gameId,
  predictions,
  onChanged,
}: {
  gameId: number
  predictions: Prediction[]
  onChanged: () => void
}) {
  const action = useAction(onChanged)
  const [expect, setExpect] = useState<Expect>('grow')
  const [days, setDays] = useState(14)
  const [reasoning, setReasoning] = useState('')

  const save = async () => {
    const saved = await action.run(() => api.predict({ game_id: gameId, expect, horizon_days: days, reasoning }))
    if (saved) setReasoning('')
  }

  return (
    <Card className="flex min-w-[320px] flex-1 flex-col gap-3">
      <div className="flex items-start gap-2">
        <div className="flex-1">
          <h2 className="t-h3 text-ink">Your call</h2>
          <p className="t-small text-ink-3">
            Say what you expect before it happens. It is checked by itself when due, against the same weekdays.
          </p>
        </div>
        <Link to="/journal" className={LINK}>
          Journal
        </Link>
      </div>

      {predictions.length ? (
        <ul className="flex flex-col">
          {predictions.map((p) => (
            <li key={p.prediction_id} className="flex flex-col gap-1 border-t border-line py-2 first:border-t-0">
              <span className="flex flex-wrap items-center gap-2">
                <span className="t-body font-medium text-ink">
                  Will {EXPECT_TEXT[p.expect]} in {p.horizon_days} days
                </span>
                <PredictionResult p={p} />
              </span>
              <span className="t-small text-ink-3">
                {fmtDate(p.made_at)}, from {fmtInt(p.baseline_players)} players. {p.reasoning}
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      <div className="mt-auto flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="t-small text-ink-2">It will</span>
          <select aria-label="Expectation" value={expect} onChange={(event) => setExpect(event.target.value as Expect)} className={FIELD}>
            <option value="grow">grow (+20 % or more)</option>
            <option value="hold">hold (within 20 %)</option>
            <option value="fall">fall (−20 % or more)</option>
          </select>
          <span className="t-small text-ink-2">within</span>
          <select aria-label="Horizon" value={days} onChange={(event) => setDays(Number(event.target.value))} className={FIELD}>
            {[7, 14, 28].map((n) => (
              <option key={n} value={n}>
                {n} days
              </option>
            ))}
          </select>
        </div>
        <textarea
          aria-label="Reasoning"
          value={reasoning}
          onChange={(event) => setReasoning(event.target.value)}
          rows={2}
          maxLength={2000}
          placeholder="Why? A prediction without a reason teaches nothing later."
          className={`${FIELD} w-full`}
        />
        <div className="flex items-center gap-2">
          <span className="t-small flex-1 text-ink-3">Stamped with today's date. It cannot be changed or backdated.</span>
          <Button kind="primary" onClick={save} disabled={!reasoning.trim() || action.busy}>
            Record
          </Button>
        </div>
        {action.error ? (
          <p className="t-small text-down" role="alert">
            {action.error}
          </p>
        ) : null}
      </div>
    </Card>
  )
}
