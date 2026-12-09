import { describe, expect, it } from 'vitest'

import { DASH, fmtCompact, fmtDate, fmtDateTime, fmtInt, fmtPct, fmtPctFromLog, fmtShare, fmtSigned } from './format'

describe('number formatting', () => {
  it('shows unknown as a dash, never as zero', () => {
    for (const format of [fmtInt, fmtCompact, fmtSigned, fmtPct, fmtPctFromLog, fmtShare, fmtDate, fmtDateTime]) {
      expect(format(null)).toBe(DASH)
      expect(format(undefined)).toBe(DASH)
    }
    expect(fmtInt(0)).toBe('0') // a real zero is still a zero
  })

  it('formats whole and compact numbers', () => {
    expect(fmtInt(5531.4)).toBe('5,531')
    expect(fmtCompact(4_218_330)).toBe('4.2M')
  })

  it('signs changes and never prints minus zero', () => {
    expect(fmtSigned(1.642)).toBe('+1.64')
    expect(fmtSigned(-0.647)).toBe('−0.65')
    expect(fmtSigned(-0.001)).toBe('0.00')
    expect(fmtSigned(0.3, 3)).toBe('+0.300')
  })

  it('turns a log change into a percentage', () => {
    expect(fmtPctFromLog(Math.log(2))).toBe('+100 %')
    expect(fmtPctFromLog(Math.log(0.5))).toBe('−50 %')
    expect(fmtPctFromLog(0)).toBe('0 %')
    expect(fmtPct(0.18)).toBe('+18 %')
    expect(fmtShare(0.986)).toBe('99 %')
  })

  it('prints times in UTC whatever the computer is set to', () => {
    const t = 1_796_256_000 // 2026-12-03T00:00:00Z
    expect(fmtDate(t)).toBe('3 Dec 2026')
    expect(fmtDate(t - 1)).toBe('2 Dec 2026')
    expect(fmtDateTime(t + 7800)).toBe('3 Dec 2026, 02:10 UTC')
  })
})
