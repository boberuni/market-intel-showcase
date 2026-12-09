/**
 * Idea validation (Phase 4): the owner's game ideas and the stored evidence around each.
 *
 * These pages show numbers and say what is unknown. They never say whether an idea is good:
 * the only verdict on screen is the one the owner typed, and it is saved together with the
 * evidence it was given on.
 */
import { type ReactNode, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { api, exportUrl } from '../api/client'
import type { Idea, IdeaDetail, IdeaGame, Taxonomy, Verdict } from '../api/types'
import { Button, ButtonLink, Card, Empty, ErrorBox, EvidenceChip, Loading, PageHeader, Tag } from '../components/ui'
import { fmtDate, fmtDateTime, fmtInt, fmtPctFromLog, fmtShare } from '../lib/format'
import { useMeta } from '../lib/meta'
import { useAction } from '../lib/useAction'
import { useApi } from '../lib/useApi'

const FIELD = 't-body rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-ink placeholder:text-ink-3'
const LINK = 't-small font-medium text-accent hover:underline disabled:text-ink-3 disabled:no-underline'
const HEAD = 't-label px-3 py-2.5 whitespace-nowrap text-ink-3'
const NUM = 't-body px-3 py-2.5 text-right tabular-nums text-ink'
const MAX_TAGS = 12

const STATUS_TEXT: Record<Idea['status'], string> = {
  exploring: 'Exploring',
  pursue: 'Pursue',
  park: 'Park',
  drop: 'Drop',
}

function StatusTag({ status }: { status: Idea['status'] }) {
  return <Tag tone={status === 'pursue' ? 'accent' : status === 'exploring' ? 'neutral' : 'warn'}>{STATUS_TEXT[status]}</Tag>
}

function Problem({ text }: { text: string | undefined }) {
  if (!text) return null
  return (
    <p className="t-small text-down" role="alert">
      {text}
    </p>
  )
}

/** Pick the gameplay terms that describe an idea, grouped the way the vocabulary groups them. */
function TagPicker({
  taxonomy,
  value,
  onChange,
}: {
  taxonomy: Taxonomy | undefined
  value: string[]
  onChange: (terms: string[]) => void
}) {
  if (!taxonomy) return <p className="t-small text-ink-3">Loading the vocabulary…</p>
  const toggle = (term: string) =>
    onChange(value.includes(term) ? value.filter((t) => t !== term) : [...value, term])
  return (
    <div className="flex flex-col gap-2">
      {taxonomy.facets.map((facet) => (
        <div key={facet.key} role="group" aria-label={facet.title} className="flex flex-wrap items-center gap-1.5">
          <span className="t-label w-28 shrink-0 text-ink-3">{facet.title}</span>
          {facet.terms.map((term) => {
            const on = value.includes(term.term)
            return (
              <button
                key={term.term}
                type="button"
                aria-pressed={on}
                title={term.description}
                disabled={!on && value.length >= MAX_TAGS}
                onClick={() => toggle(term.term)}
                className={`t-small rounded-md px-2 py-0.5 font-medium disabled:opacity-40 ${
                  on ? 'bg-accent-subtle text-accent' : 'bg-subtle text-ink-2 hover:text-ink'
                }`}
              >
                {term.label}
              </button>
            )
          })}
        </div>
      ))}
      <p className="t-small text-ink-3">
        {value.length} of {MAX_TAGS} chosen. Pick the few that define the game: comparable games are found through them.
      </p>
    </div>
  )
}

interface Draft {
  title: string
  pitch: string
  notes: string
  tags: string[]
}

function IdeaForm({
  taxonomy,
  initial,
  submitLabel,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  taxonomy: Taxonomy | undefined
  initial: Draft
  submitLabel: string
  busy: boolean
  error: string | undefined
  onSubmit: (draft: Draft) => void
  onCancel?: () => void
}) {
  const [draft, setDraft] = useState(initial)
  const set = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }))
  return (
    <div className="flex flex-col gap-3">
      <input
        aria-label="Title"
        value={draft.title}
        maxLength={120}
        onChange={(event) => set({ title: event.target.value })}
        placeholder="A working title"
        className={`${FIELD} w-full`}
      />
      <textarea
        aria-label="Pitch"
        value={draft.pitch}
        rows={2}
        maxLength={600}
        onChange={(event) => set({ pitch: event.target.value })}
        placeholder="What does the player do? One or two sentences."
        className={`${FIELD} w-full`}
      />
      <textarea
        aria-label="Notes"
        value={draft.notes}
        rows={2}
        maxLength={4000}
        onChange={(event) => set({ notes: event.target.value })}
        placeholder="Anything else: why you like it, what worries you. Optional."
        className={`${FIELD} w-full`}
      />
      <TagPicker taxonomy={taxonomy} value={draft.tags} onChange={(tags) => set({ tags })} />
      <div className="flex items-center gap-2">
        <Button kind="primary" onClick={() => onSubmit(draft)} disabled={busy || !draft.title.trim() || !draft.pitch.trim()}>
          {submitLabel}
        </Button>
        {onCancel ? <Button onClick={onCancel}>Cancel</Button> : null}
      </div>
      <Problem text={error} />
    </div>
  )
}

// --------------------------------------------------------------------------- the list

export function IdeasPage() {
  const ideas = useApi(() => api.ideas(), [])
  const taxonomy = useApi(() => api.taxonomy(), [])
  const navigate = useNavigate()
  const action = useAction(ideas.reload)

  if (ideas.error) return <ErrorBox error={ideas.error} onRetry={ideas.reload} />
  if (!ideas.data) return <Loading what="Loading ideas" />

  const create = async (draft: Draft) => {
    let created: { id: number } | undefined
    const saved = await action.run(async () => {
      created = await api.createIdea({ ...draft, notes: draft.notes.trim() || null })
    })
    if (saved && created) navigate(`/ideas/${created.id}`)
  }

  return (
    <>
      <PageHeader
        title="Ideas"
        sub="Game ideas you are weighing, and what the stored data says around each one."
      />

      <div className="flex gap-3 rounded-lg bg-accent-subtle px-4 py-3">
        <span className="shrink-0">
          <EvidenceChip level="opinion" />
        </span>
        <p className="t-body text-ink">
          An idea is yours, and so is the decision. The tool only gathers what it has stored about similar games and
          says plainly what it could not establish. It never rates an idea.
        </p>
      </div>

      {ideas.data.length === 0 ? (
        <Empty>No ideas yet. Describe one below to see the evidence around it.</Empty>
      ) : (
        <ul className="flex flex-col gap-3">
          {ideas.data.map((idea) => (
            <li key={idea.idea_id}>
              <Card className="flex flex-col gap-2">
                <div className="flex flex-wrap items-center gap-3">
                  <Link to={`/ideas/${idea.idea_id}`} className="t-h3 text-ink hover:text-accent hover:underline">
                    {idea.title}
                  </Link>
                  <StatusTag status={idea.status} />
                  <span className="t-small ml-auto text-ink-3">changed {fmtDate(idea.updated_at)}</span>
                </div>
                <p className="t-body text-ink-2">{idea.pitch}</p>
                <div className="flex flex-wrap items-center gap-1.5">
                  {idea.tags.map((tag) => (
                    <Tag key={tag.term}>{tag.label}</Tag>
                  ))}
                  {idea.tags.length === 0 ? <span className="t-small text-ink-3">no tags yet</span> : null}
                  <span className="t-small ml-auto text-ink-3">
                    {idea.references} reference game{idea.references === 1 ? '' : 's'}, {idea.reports} saved report
                    {idea.reports === 1 ? '' : 's'}
                  </span>
                </div>
              </Card>
            </li>
          ))}
        </ul>
      )}

      <Card className="flex flex-col gap-3">
        <h2 className="t-h3 text-ink">New idea</h2>
        <IdeaForm
          taxonomy={taxonomy.data}
          initial={{ title: '', pitch: '', notes: '', tags: [] }}
          submitLabel="Save idea"
          busy={action.busy}
          error={action.error}
          onSubmit={create}
        />
      </Card>
    </>
  )
}

// --------------------------------------------------------------------------- one idea

function SharedTags({ row, of }: { row: IdeaGame; of: number }) {
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <span className="t-small tabular-nums text-ink-3">
        {row.shared.length} of {of}
      </span>
      {row.shared.map((tag) => (
        <Tag
          key={tag.term}
          tone={tag.evidence === 'hypothesis' ? 'warn' : 'neutral'}
          title={
            tag.evidence === 'hypothesis'
              ? 'A guess from a word in the name. Not confirmed.'
              : tag.evidence === 'observed'
                ? "From the provider's own genre label."
                : 'Confirmed by you.'
          }
        >
          {tag.label}
          {tag.evidence === 'hypothesis' ? ' ?' : ''}
        </Tag>
      ))}
    </span>
  )
}

function Players({ row }: { row: IdeaGame }) {
  return (
    <>
      {fmtInt(row.players)}
      {row.players_basis === 'latest' ? (
        <span className="t-small block text-ink-3" title="There is no score for this game yet, so this is one reading, not an average.">
          one reading
        </span>
      ) : null}
    </>
  )
}

function GameRows({
  rows,
  of,
  last,
}: {
  rows: IdeaGame[]
  of: number
  last: (row: IdeaGame) => ReactNode
}) {
  const meta = useMeta()
  const title = (key: string) => meta?.categories.find((c) => c.key === key)?.title ?? key
  return (
    <>
      {rows.map((row) => (
        <tr key={row.game.game_id} className="border-t border-line align-top">
          <td className="py-2.5 pr-3 pl-5">
            <Link to={`/games/${row.game.game_id}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
              {row.game.name ?? `Game ${row.game.game_id}`}
            </Link>
            {row.note ? <span className="t-small block text-ink-2">{row.note}</span> : null}
          </td>
          <td className="px-3 py-2.5">
            <SharedTags row={row} of={of} />
          </td>
          <td className={NUM}>
            <Players row={row} />
          </td>
          <td className={NUM}>{fmtPctFromLog(row.growth)}</td>
          <td className="t-small px-3 py-2.5 text-ink-2">{row.categories.map(title).join(', ') || '–'}</td>
          <td className="py-2.5 pr-5 pl-3 text-right">{last(row)}</td>
        </tr>
      ))}
    </>
  )
}

function GameTableHead({ lastLabel }: { lastLabel: string }) {
  return (
    <thead className="bg-subtle">
      <tr>
        <th className={`${HEAD} pl-5`}>Game</th>
        <th className={HEAD}>Shared tags</th>
        <th className={`${HEAD} text-right`}>Players</th>
        <th className={`${HEAD} text-right`}>Growth</th>
        <th className={HEAD}>On lists</th>
        <th className={`${HEAD} pr-5 text-right`}>
          <span className="sr-only">{lastLabel}</span>
        </th>
      </tr>
    </thead>
  )
}

function Evidence({ detail, onChanged }: { detail: IdeaDetail; onChanged: () => void }) {
  const { idea, evidence } = detail
  const action = useAction(onChanged)
  const [refId, setRefId] = useState('')
  const [refNote, setRefNote] = useState('')
  const of = evidence.tags.length
  const referenced = new Set(evidence.references.map((r) => r.game.game_id))

  const addReference = async () => {
    const saved = await action.run(() => api.setIdeaReference(idea.idea_id, Number(refId), refNote.trim() || null))
    if (saved) {
      setRefId('')
      setRefNote('')
    }
  }

  return (
    <>
      <Card className="flex flex-col gap-2 border-warn/40 bg-warn-subtle">
        <h2 className="t-h3 text-ink">What could not be established</h2>
        {evidence.gaps.length === 0 ? (
          <p className="t-body text-ink-2">Nothing was flagged. That is not the same as the idea being sound.</p>
        ) : (
          <ul className="flex list-disc flex-col gap-1 pl-5">
            {evidence.gaps.map((gap) => (
              <li key={gap} className="t-body text-ink">
                {gap}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <section className="flex flex-col gap-2">
        <div className="flex items-center gap-2">
          <h2 className="t-h3 text-ink">Demand per tag</h2>
          <EvidenceChip level="hypothesis" />
        </div>
        {evidence.tags.length === 0 ? (
          <Empty>This idea has no tags yet. Edit it and pick the tags that describe what the player does.</Empty>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-line bg-surface">
            <table className="w-full border-collapse text-left">
              <thead className="bg-subtle">
                <tr>
                  <th className={`${HEAD} pl-5`}>Tag</th>
                  <th className={`${HEAD} text-right`}>Tracked games</th>
                  <th className={`${HEAD} text-right`}>Their players</th>
                  <th className={`${HEAD} text-right`}>Share of all</th>
                  <th className={`${HEAD} text-right`}>Growth</th>
                  <th className={`${HEAD} text-right`}>Clearly growing</th>
                  <th className={`${HEAD} pr-5 text-right`}>Top 3 hold</th>
                </tr>
              </thead>
              <tbody>
                {evidence.tags.map((tag) => (
                  <tr key={tag.term} className="border-t border-line">
                    <td className="py-2.5 pr-3 pl-5">
                      <Link to={`/tags/${tag.term}`} className="t-body font-medium text-ink hover:text-accent hover:underline">
                        {tag.label}
                      </Link>
                      <span className="t-small block text-ink-3">{tag.facet_title}</span>
                    </td>
                    <td className={NUM}>{fmtInt(tag.games)}</td>
                    <td className={NUM}>{fmtInt(tag.players)}</td>
                    <td className={NUM}>{fmtShare(tag.demand?.players_share)}</td>
                    <td className={NUM}>{fmtPctFromLog(tag.demand?.growth)}</td>
                    <td className={NUM}>{fmtShare(tag.demand?.growing_share)}</td>
                    <td className={`${NUM} pr-5`}>{fmtShare(tag.demand?.top3_share)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {evidence.ladder.length > 0 ? (
          <p className="t-small text-ink-2">
            How crowded the combination is:{' '}
            {evidence.ladder
              .map(
                (step) =>
                  `${fmtInt(step.games)} tracked game${step.games === 1 ? '' : 's'} share${step.games === 1 ? 's' : ''} at least ${step.at_least} of the ${of} tags`,
              )
              .join('; ')}
            .
          </p>
        ) : null}
      </section>

      <section className="flex flex-col gap-2">
        <div className="flex items-center gap-2">
          <h2 className="t-h3 text-ink">Closest games</h2>
          <EvidenceChip level="derived" />
          <span className="t-small text-ink-3">most shared tags first, then the biggest</span>
        </div>
        {evidence.comparables.length === 0 ? (
          <Empty>No tracked game carries any of this idea's tags.</Empty>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-line bg-surface">
            <table className="w-full border-collapse text-left">
              <GameTableHead lastLabel="Reference" />
              <tbody>
                <GameRows
                  rows={evidence.comparables}
                  of={of}
                  last={(row) =>
                    referenced.has(row.game.game_id) ? (
                      <span className="t-small text-ink-3">reference</span>
                    ) : (
                      <button
                        type="button"
                        className={LINK}
                        disabled={action.busy}
                        aria-label={`Make ${row.game.name ?? `game ${row.game.game_id}`} a reference`}
                        onClick={() => action.run(() => api.setIdeaReference(idea.idea_id, row.game.game_id, null))}
                      >
                        Make reference
                      </button>
                    )
                  }
                />
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="flex flex-col gap-2">
        <div className="flex items-center gap-2">
          <h2 className="t-h3 text-ink">Your reference games</h2>
          <EvidenceChip level="opinion" />
          <span className="t-small text-ink-3">games you say this idea is like</span>
        </div>
        {evidence.references.length > 0 ? (
          <div className="overflow-x-auto rounded-xl border border-line bg-surface">
            <table className="w-full border-collapse text-left">
              <GameTableHead lastLabel="Remove" />
              <tbody>
                <GameRows
                  rows={evidence.references}
                  of={of}
                  last={(row) => (
                    <button
                      type="button"
                      className={LINK}
                      disabled={action.busy}
                      aria-label={`Remove ${row.game.name ?? `game ${row.game.game_id}`} from the references`}
                      onClick={() => action.run(() => api.removeIdeaReference(idea.idea_id, row.game.game_id))}
                    >
                      Remove
                    </button>
                  )}
                />
              </tbody>
            </table>
          </div>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          <input
            aria-label="Game id"
            type="number"
            min={1}
            value={refId}
            onChange={(event) => setRefId(event.target.value)}
            placeholder="Game id"
            className={`${FIELD} w-28`}
          />
          <input
            aria-label="Why this game"
            value={refNote}
            maxLength={500}
            onChange={(event) => setRefNote(event.target.value)}
            placeholder="Why it is a reference (optional)"
            className={`${FIELD} min-w-64 flex-1`}
          />
          <Button onClick={addReference} disabled={!refId || action.busy}>
            Add reference
          </Button>
        </div>
        <p className="t-small text-ink-3">The game id is the number in a game page's address. Search finds games by name.</p>
        <Problem text={action.error} />
      </section>

      {evidence.notes.length > 0 || evidence.predictions.length > 0 ? (
        <Card className="flex flex-col gap-2">
          <div className="flex items-center gap-2">
            <h2 className="t-h3 text-ink">What you already wrote about these games</h2>
            <EvidenceChip level="opinion" />
          </div>
          <ul className="flex flex-col">
            {evidence.notes.map((note) => (
              <li key={`${note.game.game_id}:${note.played_at}`} className="border-t border-line py-2 first:border-t-0">
                <span className="t-small text-ink-3">
                  {note.game.name ?? `Game ${note.game.game_id}`}, played {fmtDate(note.played_at)}
                  {note.rating != null ? `, ${note.rating} of 5` : ''}
                </span>
                <span className="t-body block whitespace-pre-wrap text-ink-2">{note.notes}</span>
              </li>
            ))}
            {evidence.predictions.map((p) => (
              <li key={`${p.game.game_id}:${p.made_at}`} className="t-small border-t border-line py-2 text-ink-2 first:border-t-0">
                {p.game.name ?? `Game ${p.game.game_id}`}: you expected it to {p.expect} within {p.horizon_days} days (
                {fmtDate(p.made_at)}).{' '}
                {p.status === 'open' ? 'Still open.' : p.status !== 'checked' ? 'Could not be checked.' : p.correct ? 'Right.' : `Wrong: it did ${p.actual}.`}
              </li>
            ))}
          </ul>
        </Card>
      ) : null}
    </>
  )
}

function VerdictCard({ detail, onChanged }: { detail: IdeaDetail; onChanged: () => void }) {
  const action = useAction(onChanged)
  const [verdict, setVerdict] = useState<Verdict | ''>('')
  const [reasoning, setReasoning] = useState('')
  const id = detail.idea.idea_id
  const latest = detail.reports.find((r) => r.verdict != null)

  const save = async () => {
    const saved = await action.run(() =>
      api.saveIdeaReport(id, { verdict: verdict || null, reasoning: reasoning.trim() || null }),
    )
    if (saved) {
      setVerdict('')
      setReasoning('')
    }
  }

  return (
    <Card className="flex flex-col gap-3">
      <div className="flex items-start gap-2">
        <div className="flex-1">
          <h2 className="t-h3 text-ink">Your verdict</h2>
          <p className="t-small text-ink-3">
            Saved together with the evidence above, exactly as it stands today. It cannot be edited later; a new
            verdict replaces it, and the old one stays on record.
          </p>
        </div>
        <EvidenceChip level="opinion" />
      </div>

      {latest ? (
        <div className="rounded-lg bg-subtle px-4 py-3">
          <p className="t-body text-ink">
            <span className="font-medium">{STATUS_TEXT[latest.verdict ?? 'exploring']}</span>, decided {fmtDate(latest.created_at)}
          </p>
          <p className="t-body whitespace-pre-wrap text-ink-2">{latest.reasoning}</p>
        </div>
      ) : (
        <p className="t-body text-ink-2">No verdict yet.</p>
      )}

      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Verdict"
            value={verdict}
            onChange={(event) => setVerdict(event.target.value as Verdict | '')}
            className={FIELD}
          >
            <option value="">No decision: just keep today's evidence</option>
            <option value="pursue">Pursue</option>
            <option value="park">Park</option>
            <option value="drop">Drop</option>
          </select>
        </div>
        <textarea
          aria-label="Reasoning"
          value={reasoning}
          rows={3}
          maxLength={4000}
          onChange={(event) => setReasoning(event.target.value)}
          placeholder="Why, on this evidence? A verdict needs a reason you can re-read later."
          className={`${FIELD} w-full`}
        />
        <div>
          <Button kind="primary" onClick={save} disabled={action.busy || (verdict !== '' && !reasoning.trim())}>
            {verdict ? 'Save verdict with today’s evidence' : 'Save today’s evidence'}
          </Button>
        </div>
        <Problem text={action.error} />
      </div>

      {detail.reports.length > 0 ? (
        <div className="flex flex-col gap-1 border-t border-line pt-3">
          <h3 className="t-label text-ink-3">Saved reports</h3>
          <ul className="flex flex-col">
            {detail.reports.map((report) => (
              <li key={report.report_id} className="t-small flex flex-wrap items-baseline gap-2 py-1 text-ink-2">
                <span className="tabular-nums text-ink-3">#{report.report_id}</span>
                <span>{fmtDateTime(report.created_at)}</span>
                <span className="font-medium text-ink">{report.verdict ? STATUS_TEXT[report.verdict] : 'evidence only'}</span>
                <span className="min-w-0 flex-1 truncate">{report.reasoning}</span>
                <a className={LINK} href={exportUrl.ideaMarkdown(id, report.report_id)} download>
                  Download as saved
                </a>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </Card>
  )
}

export function IdeaPage() {
  const id = Number(useParams().id)
  const detail = useApi(() => api.idea(id), [id])
  const taxonomy = useApi(() => api.taxonomy(), [])
  const navigate = useNavigate()
  const [editing, setEditing] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const action = useAction(detail.reload)

  if (detail.error) return <ErrorBox error={detail.error} onRetry={detail.reload} />
  if (!detail.data) return <Loading what="Loading the idea" />
  const { idea, evidence } = detail.data
  const context = evidence.context

  const save = async (draft: Draft) => {
    const saved = await action.run(() => api.updateIdea(id, { ...draft, notes: draft.notes.trim() || null }))
    if (saved) setEditing(false)
  }
  const remove = async () => {
    const gone = await action.run(() => api.deleteIdea(id))
    if (gone) navigate('/ideas')
  }

  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Ideas', to: '/ideas' }, { label: idea.title }]}
        title={idea.title}
        tags={<StatusTag status={idea.status} />}
        sub={`Evidence as of ${fmtDateTime(context.data_as_of)}, from ${fmtInt(context.games_tracked)} tracked games.`}
        actions={
          <>
            <ButtonLink href={exportUrl.ideaMarkdown(id)} download>
              Download note
            </ButtonLink>
            <Button onClick={() => setEditing((on) => !on)}>{editing ? 'Close editor' : 'Edit'}</Button>
            {confirmDelete ? (
              <Button onClick={remove} disabled={action.busy}>
                Delete for good
              </Button>
            ) : (
              <Button onClick={() => setConfirmDelete(true)}>Delete</Button>
            )}
          </>
        }
      />
      {confirmDelete ? (
        <p className="t-small text-down" role="alert">
          Deleting removes the idea, its references and every saved report. There is no undo.
        </p>
      ) : null}

      <Card className="flex flex-col gap-3">
        <div className="flex items-start gap-2">
          <h2 className="t-h3 flex-1 text-ink">The idea</h2>
          <EvidenceChip level="opinion" />
        </div>
        {editing ? (
          <IdeaForm
            key={idea.updated_at}
            taxonomy={taxonomy.data}
            initial={{ title: idea.title, pitch: idea.pitch, notes: idea.notes ?? '', tags: idea.tags.map((t) => t.term) }}
            submitLabel="Save changes"
            busy={action.busy}
            error={action.error}
            onSubmit={save}
            onCancel={() => setEditing(false)}
          />
        ) : (
          <>
            <p className="t-body whitespace-pre-wrap text-ink">{idea.pitch}</p>
            {idea.notes ? <p className="t-body whitespace-pre-wrap text-ink-2">{idea.notes}</p> : null}
            <div className="flex flex-wrap gap-1.5">
              {idea.tags.map((tag) => (
                <Tag key={tag.term} title={tag.facet_title}>
                  {tag.label}
                </Tag>
              ))}
              {idea.tags.length === 0 ? <span className="t-small text-ink-3">no tags yet</span> : null}
            </div>
            <Problem text={action.error} />
          </>
        )}
      </Card>

      <Evidence detail={detail.data} onChanged={detail.reload} />
      <VerdictCard detail={detail.data} onChanged={detail.reload} />

      <p className="t-small text-ink-3">
        {context.attribution}{' '}
        {context.score_run
          ? `Method ${context.score_run.method_version}; ${fmtInt(context.score_run.games_scored)} games had enough history to score.`
          : 'No score run yet.'}{' '}
        Vocabulary {context.taxonomy_version}.
      </p>
    </>
  )
}
