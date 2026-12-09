/**
 * Turning numbers into text.
 *
 * One rule runs through all of these: a value that is unknown (`null` or `undefined`) is shown
 * as a dash. It is never shown as 0, because 0 is a real answer ("no change", "nobody playing").
 */

export const DASH = '–'
export const DAY = 86_400

type Maybe = number | null | undefined

const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })

/** 5531.4 -> "5,531" */
export function fmtInt(value: Maybe): string {
  return value == null ? DASH : whole.format(value)
}

/** 4218330 -> "4.2M" */
export function fmtCompact(value: Maybe): string {
  return value == null ? DASH : compact.format(value)
}

/** A signed number with fixed decimals: 1.642 -> "+1.64". */
export function fmtSigned(value: Maybe, digits = 2): string {
  if (value == null) return DASH
  const text = Math.abs(value).toFixed(digits)
  if (Number(text) === 0) return text // never "-0.00"
  return (value > 0 ? '+' : '−') + text
}

/** A log change as a signed percentage: ln(2) -> "+100 %". */
export function fmtPctFromLog(log: Maybe, digits = 0): string {
  if (log == null) return DASH
  return fmtPct(Math.exp(log) - 1, digits)
}

/** A fraction as a signed percentage: 0.18 -> "+18 %". */
export function fmtPct(fraction: Maybe, digits = 0): string {
  if (fraction == null) return DASH
  const text = Math.abs(fraction * 100).toFixed(digits)
  if (Number(text) === 0) return `${text} %`
  return `${fraction > 0 ? '+' : '−'}${text} %`
}

/** 0.75 -> "75 %" (no sign). */
export function fmtShare(fraction: Maybe): string {
  return fraction == null ? DASH : `${Math.round(fraction * 100)} %`
}

const dateFormat = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
const shortDateFormat = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const timeFormat = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })

/** Unix seconds -> "3 Dec 2026". All times in this tool are UTC. */
export function fmtDate(epoch: Maybe): string {
  return epoch == null ? DASH : dateFormat.format(epoch * 1000)
}

export function fmtShortDate(epoch: Maybe): string {
  return epoch == null ? DASH : shortDateFormat.format(epoch * 1000)
}

/** Unix seconds -> "4 Dec 2026, 02:50 UTC". */
export function fmtDateTime(epoch: Maybe): string {
  return epoch == null ? DASH : `${dateFormat.format(epoch * 1000)}, ${timeFormat.format(epoch * 1000)} UTC`
}

/** What each evidence level means, in one line. */
export const EVIDENCE_HELP: Record<string, string> = {
  observed: 'As the provider reported it.',
  derived: 'Arithmetic on observed values: averages, growth, trend.',
  inferred: 'Needs an assumption, such as a steady state.',
  hypothesis: 'Our claim: a category, score or threshold. Not validated on real games.',
  opinion: 'A human or AI judgment.',
}

/** The method's internal flags, in words. */
export const LABEL_TEXT: Record<string, string> = {
  spike: 'spike',
  update_bump: 'update bump',
  unconfirmed: 'unconfirmed',
  lower_resolution: 'daily data',
  new: 'new',
  unusual_count: 'unusual count',
  count_distrusted: 'count distrusted',
}

export const LABEL_HELP: Record<string, string> = {
  spike: 'A short burst that has already ended.',
  update_bump: 'The rise began right after an update and has not yet held five days.',
  unconfirmed: 'The rise has not yet held five days, so it cannot be told from a spike.',
  lower_resolution: "Only the provider's daily averages are held for this game, not hourly readings.",
  new: 'Created recently, or first seen by this tool recently.',
  unusual_count:
    'Its player count barely moves over a day, implies visits that last for hours, or jumps and drops while visits stay the same. That can be bots or real players who idle; the data cannot tell which.',
  count_distrusted: 'You marked this player count as one you do not trust.',
}

export const TIER_TEXT: Record<string, string> = {
  hot: 'Followed hourly',
  warm: 'Followed daily',
  cold: 'Seen in lists only',
  dormant: 'Not seen lately',
}
