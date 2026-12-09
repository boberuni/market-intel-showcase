import { describe, expect, it } from 'vitest'

import { indexTo100, sparkTone, weekChange, withGaps } from './series'

const HOUR = 3600
const DAY = 86_400

describe('withGaps', () => {
  it('puts an explicit break where buckets are missing, so no line is drawn across them', () => {
    const points = [
      { t: 0, players: 100 },
      { t: HOUR, players: 110 },
      { t: 4 * HOUR, players: 90 }, // two hours missing before this one
    ]
    expect(withGaps(points, HOUR)).toEqual([
      [0, 100],
      [HOUR * 1000, 110],
      [2 * HOUR * 1000, null],
      [4 * HOUR * 1000, 90],
    ])
  })

  it('leaves a complete series alone, and keeps a real zero', () => {
    const points = [
      { t: 0, players: 0 },
      { t: DAY, players: 5 },
    ]
    expect(withGaps(points, DAY)).toEqual([
      [0, 0],
      [DAY * 1000, 5],
    ])
    expect(withGaps([], DAY)).toEqual([])
  })
})

describe('indexTo100', () => {
  it('rescales to the first known value and keeps gaps as gaps', () => {
    expect(indexTo100([null, 50, 100, null, 25])).toEqual([null, 100, 200, null, 50])
    expect(indexTo100([null, null])).toEqual([null, null])
  })
})

describe('sparkTone', () => {
  it('reads direction from the first and last known values', () => {
    expect(sparkTone([100, null, 150])).toBe('up')
    expect(sparkTone([100, 90, 60])).toBe('down')
    expect(sparkTone([100, 140, 101])).toBe('neutral')
    expect(sparkTone([null, 5])).toBe('neutral')
  })
})

describe('weekChange', () => {
  const point = (day: number, index_value: number, segment = 1) => ({ day: day * DAY, index_value, segment })

  it('compares the latest day with the same weekday a week earlier', () => {
    const index = Array.from({ length: 8 }, (_, i) => point(i, 100 + i * 3))
    expect(weekChange(index)).toBeCloseTo(0.21)
  })

  it('gives no answer across a break in the chain, or with too few days', () => {
    expect(weekChange([point(0, 100, 1), ...Array.from({ length: 7 }, (_, i) => point(i + 1, 100, 2))])).toBeNull()
    expect(weekChange([point(0, 100), point(1, 104)])).toBeNull()
    expect(weekChange([])).toBeNull()
  })
})
