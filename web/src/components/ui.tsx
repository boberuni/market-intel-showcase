/**
 * Small building blocks, one per component in the Figma file (docs/design.md).
 * They hold no data logic: they only decide how something looks.
 */
import type { ReactNode } from 'react'
import { Link } from 'react-router'

import type { Confidence, Evidence } from '../api/types'
import { EVIDENCE_HELP, LABEL_HELP, LABEL_TEXT } from '../lib/format'

const EVIDENCE_STYLE: Record<Evidence, string> = {
  observed: 'bg-ev-observed-subtle text-ev-observed',
  derived: 'bg-ev-derived-subtle text-ev-derived',
  inferred: 'bg-ev-inferred-subtle text-ev-inferred',
  hypothesis: 'bg-ev-hypothesis-subtle text-ev-hypothesis',
  opinion: 'bg-subtle text-ink-2',
}

/** How firm the statement next to it is. */
export function EvidenceChip({ level }: { level: Evidence }) {
  return (
    <span
      className={`t-label inline-block rounded-full px-2 py-0.5 normal-case ${EVIDENCE_STYLE[level]}`}
      title={EVIDENCE_HELP[level]}
    >
      {level}
    </span>
  )
}

const CONFIDENCE_DOT: Record<Confidence, string> = {
  high: 'bg-up',
  medium: 'bg-warn',
  low: 'bg-down',
}

const CONFIDENCE_HELP: Record<Confidence, string> = {
  high: 'Hourly data, at least 90 % of time slots matched, two weeks of history.',
  medium: 'Hourly data with fewer matched slots or less history.',
  low: 'Daily data only, or too little history to check for spikes.',
}

/** How much data stands behind a game's numbers. The word carries the meaning, not the dot. */
export function ConfidenceBadge({ level }: { level: Confidence | null | undefined }) {
  if (!level) return <span className="text-ink-3">–</span>
  return (
    <span className="t-small inline-flex items-center gap-1.5 font-medium text-ink-2" title={CONFIDENCE_HELP[level]}>
      <span className={`size-2 rounded-full ${CONFIDENCE_DOT[level]}`} aria-hidden="true" />
      {level}
    </span>
  )
}

const TAG_STYLE = {
  neutral: 'bg-subtle text-ink-2',
  warn: 'bg-warn-subtle text-warn',
  accent: 'bg-accent-subtle text-accent',
}

export function Tag({
  tone = 'neutral',
  title,
  children,
}: {
  tone?: keyof typeof TAG_STYLE
  title?: string
  children: ReactNode
}) {
  return (
    <span className={`t-small inline-block rounded-md px-2 py-0.5 font-medium whitespace-nowrap ${TAG_STYLE[tone]}`} title={title}>
      {children}
    </span>
  )
}

/** The method's flags for a game (unconfirmed, update bump, daily data...), as tags. */
export function FlagTags({ labels }: { labels: string[] }) {
  const shown = labels.filter((label) => label !== 'new')
  if (shown.length === 0) return null
  return (
    <span className="inline-flex flex-wrap gap-1.5">
      {shown.map((label) => (
        <Tag key={label} tone={label === 'lower_resolution' ? 'neutral' : 'warn'} title={LABEL_HELP[label]}>
          {LABEL_TEXT[label] ?? label}
        </Tag>
      ))}
    </span>
  )
}

export function Card({ className = '', children }: { className?: string; children: ReactNode }) {
  return <section className={`rounded-xl border border-line bg-surface p-5 ${className}`}>{children}</section>
}

/** One headline number with its label and a supporting line. */
export function StatTile({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1 rounded-xl border border-line bg-surface px-5 py-4">
      <span className="t-label text-ink-3">{label}</span>
      <span className="t-metric text-ink">{value}</span>
      {sub ? <span className="t-small text-ink-3">{sub}</span> : null}
    </div>
  )
}

export function PageHeader({
  crumbs,
  title,
  sub,
  actions,
  tags,
}: {
  crumbs?: { label: string; to?: string }[]
  title: string
  sub?: ReactNode
  actions?: ReactNode
  tags?: ReactNode
}) {
  return (
    <header className="flex flex-col gap-3">
      {crumbs ? (
        <nav aria-label="Breadcrumb" className="t-small text-ink-3">
          {crumbs.map((crumb, i) => (
            <span key={crumb.label}>
              {i > 0 ? <span className="px-1.5">/</span> : null}
              {crumb.to ? (
                <Link to={crumb.to} className="hover:text-ink hover:underline">
                  {crumb.label}
                </Link>
              ) : (
                crumb.label
              )}
            </span>
          ))}
        </nav>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="t-display text-ink">{title}</h1>
            {tags}
          </div>
          {sub ? <p className="t-body text-ink-2">{sub}</p> : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
    </header>
  )
}

const BUTTON_STYLE = {
  primary: 'bg-accent text-on-dark hover:bg-accent/90',
  secondary: 'border border-line-strong bg-surface text-ink hover:bg-subtle',
}
const BUTTON_BASE = 't-body inline-flex items-center rounded-lg px-3.5 py-2 font-medium disabled:opacity-50'

export function Button({
  kind = 'secondary',
  onClick,
  disabled,
  children,
}: {
  kind?: keyof typeof BUTTON_STYLE
  onClick: () => void
  disabled?: boolean
  children: ReactNode
}) {
  return (
    <button type="button" className={`${BUTTON_BASE} ${BUTTON_STYLE[kind]}`} onClick={onClick} disabled={disabled}>
      {children}
    </button>
  )
}

/** A link that looks like a button: for downloads (`download`) and for navigation. */
export function ButtonLink({
  href,
  download,
  kind = 'secondary',
  children,
}: {
  href: string
  download?: boolean
  kind?: keyof typeof BUTTON_STYLE
  children: ReactNode
}) {
  const className = `${BUTTON_BASE} ${BUTTON_STYLE[kind]}`
  if (download) {
    return (
      <a className={className} href={href} download>
        {children}
      </a>
    )
  }
  return (
    <Link className={className} to={href}>
      {children}
    </Link>
  )
}

/** Shown while the first answer is on its way. */
export function Loading({ what = 'Loading' }: { what?: string }) {
  return (
    <p className="t-body py-10 text-center text-ink-3" role="status">
      {what}…
    </p>
  )
}

export function ErrorBox({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  return (
    <div className="rounded-xl border border-down/30 bg-down-subtle p-5" role="alert">
      <p className="t-h3 text-down">Something went wrong</p>
      <p className="t-body mt-1 text-ink-2">{error.message}</p>
      {onRetry ? (
        <div className="mt-3">
          <Button onClick={onRetry}>Try again</Button>
        </div>
      ) : null}
    </div>
  )
}

/** "Nothing here" is an answer too: say why, in a sentence. */
export function Empty({ children }: { children: ReactNode }) {
  return <p className="t-body rounded-xl border border-dashed border-line-strong p-8 text-center text-ink-3">{children}</p>
}

/** A row of mutually exclusive choices (resolution, time range). */
export function Segmented<T extends string | number>({
  label,
  options,
  value,
  onChange,
}: {
  label: string
  options: { value: T; label: string }[]
  value: T
  onChange: (value: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex gap-1">
      {options.map((option) => (
        <button
          key={String(option.value)}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
          className={`t-small rounded-md px-2 py-0.5 font-medium ${
            option.value === value ? 'bg-accent-subtle text-accent' : 'bg-subtle text-ink-2 hover:text-ink'
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}
