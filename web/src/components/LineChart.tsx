/**
 * The chart library is large, so it is loaded only when a page actually shows a chart.
 * This file is the small door to it; the chart itself is in LineChartImpl.tsx.
 */
import { lazy, Suspense } from 'react'

import type { LineChartProps } from './LineChartImpl'

export type { ChartBand, ChartSeries } from './LineChartImpl'

const Impl = lazy(() => import('./LineChartImpl').then((module) => ({ default: module.LineChart })))

export function LineChart(props: LineChartProps) {
  return (
    <Suspense fallback={<div style={{ height: props.height ?? 260 }} role="status" aria-label="Loading chart" />}>
      <Impl {...props} />
    </Suspense>
  )
}
