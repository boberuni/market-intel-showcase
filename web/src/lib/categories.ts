import type { Member } from '../api/types'
import { fmtInt, fmtPctFromLog, fmtSigned } from './format'

/**
 * Each category ranks by a different number (see docs/methodology.md, section 13 point 11).
 * This says what that number is called and how to print it.
 */
export const RANKED_BY: Record<string, { header: string; help: string; text: (m: Member) => string }> = {
  early_signal: {
    header: 'Early signal E',
    help: 'Damped growth of the last 24 hours against the 24 hours before.',
    text: (m) => fmtSigned(m.score),
  },
  rapid_breakout: {
    header: 'Growth G',
    help: 'Damped growth: the last 3 days against the same weekdays a week earlier.',
    text: (m) => fmtSigned(m.score),
  },
  sustained_growth: {
    header: 'Trend / day',
    help: 'Typical day-to-day growth over 14 days (Theil-Sen slope).',
    text: (m) => fmtPctFromLog(m.score),
  },
  small_high_potential: {
    header: 'Engagement',
    help: 'Average position among small tracked games on engagement measures (1 = best).',
    text: (m) => m.score.toFixed(2),
  },
  established: {
    header: 'Players',
    help: 'Average players over the last 3 complete days.',
    text: (m) => fmtInt(m.score),
  },
  declining: {
    header: 'Trend / day',
    help: 'Typical day-to-day change over 14 days (Theil-Sen slope).',
    text: (m) => fmtPctFromLog(-m.score),
  },
  resurgence: {
    header: 'Growth G',
    help: 'Damped growth: the last 3 days against the same weekdays a week earlier.',
    text: (m) => fmtSigned(m.score),
  },
}

export function rankedText(key: string, member: Member): string {
  return (RANKED_BY[key]?.text ?? ((m: Member) => m.score.toFixed(2)))(member)
}
