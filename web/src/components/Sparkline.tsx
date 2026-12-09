import { fmtInt } from '../lib/format'
import { sparkTone, type SparkTone } from '../lib/series'

const STROKE: Record<SparkTone, string> = { up: '#067647', down: '#b42318', neutral: '#98a2b3' }

/**
 * A tiny line of recent daily values.
 *
 * - A day with no valid reading (`null`) leaves a **gap** in the line. It is never drawn as 0.
 * - The vertical scale covers at least 25 % of the largest value, so a level game draws as a
 *   level line and not as a zigzag of noise blown up to full height.
 */
export function Sparkline({
  values,
  width = 112,
  height = 28,
  tone,
}: {
  values: (number | null)[]
  width?: number
  height?: number
  tone?: SparkTone
}) {
  const known = values.filter((v): v is number => v != null)
  if (known.length === 0) {
    return <span className="t-small text-ink-3">no data</span>
  }
  const hi = Math.max(...known)
  const lo = Math.min(...known)
  const span = Math.max(hi - lo, hi * 0.25, 1)
  const mid = (hi + lo) / 2
  const x = (i: number) => (values.length === 1 ? width / 2 : 1 + (i / (values.length - 1)) * (width - 2))
  const y = (v: number) => height / 2 - ((v - mid) / span) * (height - 4)

  // Split the series into runs of consecutive known values; each run is one line.
  const runs: { i: number; v: number }[][] = []
  let run: { i: number; v: number }[] = []
  values.forEach((v, i) => {
    if (v == null) {
      if (run.length) runs.push(run)
      run = []
    } else {
      run.push({ i, v })
    }
  })
  if (run.length) runs.push(run)

  const colour = STROKE[tone ?? sparkTone(values)]
  const missing = values.length - known.length
  const label =
    `Last ${values.length} days: from ${fmtInt(known[0])} to ${fmtInt(known[known.length - 1])} players` +
    (missing ? `, ${missing} day(s) with no reading` : '')

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label}>
      <title>{label}</title>
      {runs.map((points) =>
        points.length === 1 ? (
          <circle key={points[0].i} cx={x(points[0].i)} cy={y(points[0].v)} r={1.5} fill={colour} />
        ) : (
          <polyline
            key={points[0].i}
            points={points.map((p) => `${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ')}
            fill="none"
            stroke={colour}
            strokeWidth={1.5}
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        ),
      )}
    </svg>
  )
}
