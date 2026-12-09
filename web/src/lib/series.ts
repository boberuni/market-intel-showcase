/** Helpers for time series. They keep one rule: a missing reading stays missing. */

export type SparkTone = 'up' | 'down' | 'neutral'

/** Which way a series went, from its first and last known values. */
export function sparkTone(values: (number | null)[]): SparkTone {
  const known = values.filter((v): v is number => v != null)
  if (known.length < 2) return 'neutral'
  const change = (known[known.length - 1] - known[0]) / Math.max(known[0], 1)
  if (change > 0.05) return 'up'
  if (change < -0.05) return 'down'
  return 'neutral'
}

export type ChartPoint = [timeMs: number, value: number | null]

/**
 * Turn the API's points into chart points, putting an explicit `null` wherever buckets are
 * missing.
 *
 * The API leaves missing buckets out. A chart library would join the points on either side
 * with a straight line, which would draw data that was never recorded. A `null` makes the line
 * break instead.
 */
export function withGaps(points: { t: number; players: number }[], stepSeconds: number): ChartPoint[] {
  const out: ChartPoint[] = []
  let previous: number | undefined
  for (const point of points) {
    if (previous !== undefined && point.t - previous > stepSeconds) {
      out.push([(previous + stepSeconds) * 1000, null])
    }
    out.push([point.t * 1000, point.players])
    previous = point.t
  }
  return out
}

/** Rescale a series so its first known value is 100 (to compare games of different size). */
export function indexTo100(values: (number | null)[]): (number | null)[] {
  const base = values.find((v): v is number => v != null && v > 0)
  if (base === undefined) return values.map(() => null)
  return values.map((v) => (v == null ? null : (v / base) * 100))
}

/** The market index's change over the last 7 days, if those days are in one unbroken stretch. */
export function weekChange(index: { day: number; index_value: number; segment: number }[]): number | null {
  const last = index[index.length - 1]
  if (!last) return null
  const before = index.find((p) => p.day === last.day - 7 * 86_400)
  if (!before || before.segment !== last.segment) return null
  return last.index_value / before.index_value - 1
}
