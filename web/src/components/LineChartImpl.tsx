/**
 * The one line chart used across the dashboard (market index, a game's players, comparisons).
 *
 * How it works
 * - It wraps Apache ECharts. Only the pieces used are imported, which keeps the bundle small.
 * - `null` values break the line (`connectNulls: false`): a missing reading is a gap, never 0.
 * - One y-axis only. Series of very different size are compared by indexing them, not by
 *   adding a second axis.
 * - Hovering shows a crosshair and one tooltip listing every series at that time. The tooltip
 *   is built from DOM nodes with `textContent`, because game names come from outside.
 * - Two or more series get a legend. Text is always in the normal text colours; the coloured
 *   line key beside it carries the identity.
 * - "View as table" gives the same numbers without the chart.
 */
import { LineChart as EChartsLine } from 'echarts/charts'
import { GridComponent, MarkAreaComponent, TooltipComponent } from 'echarts/components'
import * as echarts from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { useEffect, useRef } from 'react'

import { fmtDate, fmtDateTime, fmtInt } from '../lib/format'
import type { ChartPoint } from '../lib/series'

echarts.use([EChartsLine, GridComponent, TooltipComponent, MarkAreaComponent, CanvasRenderer])

export interface ChartSeries {
  name: string
  colour: string
  points: ChartPoint[]
}

/** A shaded time span behind the lines (the windows growth is measured between). */
export interface ChartBand {
  from: number // ms
  to: number // ms
  label: string
  colour: string
}

export interface LineChartProps {
  series: ChartSeries[]
  ariaLabel: string
  bands?: ChartBand[]
  height?: number
  area?: boolean
  /** Hourly data shows the time of day in the tooltip; daily data shows the date only. */
  hourly?: boolean
  valueFormat?: (value: number) => string
  /** Start the y-axis at zero (right for player counts; an index reads better without). */
  fromZero?: boolean
}

const INK_3 = '#667085'
const GRID = '#e4e7ec'
const AXIS = '#d0d5dd'

export function LineChart({
  series,
  ariaLabel,
  bands = [],
  height = 260,
  area = false,
  hourly = false,
  valueFormat = fmtInt,
  fromZero = true,
}: LineChartProps) {
  const holder = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)

  // Create the chart once, and keep it the size of its container.
  useEffect(() => {
    if (!holder.current) return
    const instance = echarts.init(holder.current)
    chart.current = instance
    const observer = new ResizeObserver(() => instance.resize())
    observer.observe(holder.current)
    return () => {
      observer.disconnect()
      instance.dispose()
      chart.current = null
    }
  }, [])

  useEffect(() => {
    chart.current?.setOption(
      {
        useUTC: true,
        animation: false,
        grid: { left: 56, right: 16, top: 16, bottom: 28 },
        xAxis: {
          type: 'time',
          axisLine: { lineStyle: { color: AXIS } },
          axisTick: { show: false },
          axisLabel: { color: INK_3, fontSize: 11, hideOverlap: true },
          splitLine: { show: false },
        },
        yAxis: {
          type: 'value',
          scale: !fromZero,
          axisLabel: { color: INK_3, fontSize: 11, formatter: (v: number) => valueFormat(v) },
          splitLine: { lineStyle: { color: GRID, width: 1 } },
        },
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'line', lineStyle: { color: '#98a2b3', width: 1, type: 'solid' } },
          backgroundColor: '#ffffff',
          borderColor: GRID,
          borderWidth: 1,
          padding: 10,
          formatter: (params: unknown) => tooltipContent(params, hourly, valueFormat),
        },
        series: series.map((s, i) => ({
          type: 'line',
          name: s.name,
          data: s.points,
          connectNulls: false,
          showSymbol: false,
          symbolSize: 8,
          lineStyle: { width: 2, color: s.colour, cap: 'round', join: 'round' },
          itemStyle: { color: s.colour, borderColor: '#ffffff', borderWidth: 2 },
          areaStyle: area ? { color: s.colour, opacity: 0.1 } : undefined,
          emphasis: { disabled: true },
          markArea:
            i === 0 && bands.length
              ? {
                  silent: true,
                  data: bands.map((band) => [
                    {
                      xAxis: band.from,
                      itemStyle: { color: band.colour, opacity: 0.1 },
                      label: { show: true, position: 'insideTop', color: INK_3, fontSize: 11, formatter: band.label },
                    },
                    { xAxis: band.to },
                  ]),
                }
              : undefined,
        })),
      },
      { notMerge: true },
    )
  }, [series, bands, area, hourly, valueFormat, fromZero])

  return (
    <div className="flex flex-col gap-2">
      {series.length > 1 ? (
        <ul className="flex flex-wrap gap-x-4 gap-y-1" aria-label="Legend">
          {series.map((s) => (
            <li key={s.name} className="t-small flex items-center gap-1.5 text-ink-2">
              <span className="h-0.5 w-4 rounded-full" style={{ background: s.colour }} aria-hidden="true" />
              {s.name}
            </li>
          ))}
        </ul>
      ) : null}
      <div ref={holder} style={{ height }} role="img" aria-label={ariaLabel} />
      <ChartTable series={series} hourly={hourly} valueFormat={valueFormat} />
    </div>
  )
}

/** The tooltip body: time on top, then one row per series with the value first. */
function tooltipContent(params: unknown, hourly: boolean, valueFormat: (v: number) => string): HTMLElement {
  const rows = (Array.isArray(params) ? params : [params]) as {
    seriesName?: string
    color?: string
    value?: [number, number | null]
  }[]
  const box = document.createElement('div')
  box.style.cssText = 'font: 12px/18px "Inter Variable", system-ui, sans-serif; color: #101828; min-width: 140px;'
  const time = rows[0]?.value?.[0]
  if (typeof time === 'number') {
    const head = document.createElement('div')
    head.style.cssText = 'color: #667085; margin-bottom: 4px;'
    head.textContent = hourly ? fmtDateTime(time / 1000) : fmtDate(time / 1000)
    box.appendChild(head)
  }
  for (const row of rows) {
    const line = document.createElement('div')
    line.style.cssText = 'display: flex; align-items: center; gap: 8px;'
    const key = document.createElement('span')
    key.style.cssText = `width: 12px; height: 2px; border-radius: 1px; background: ${String(row.color ?? '#101828')};`
    const value = document.createElement('strong')
    value.style.cssText = 'font-weight: 600;'
    const v = row.value?.[1]
    value.textContent = typeof v === 'number' ? valueFormat(v) : 'no reading'
    const name = document.createElement('span')
    name.style.cssText = 'color: #475467;'
    name.textContent = row.seriesName ?? ''
    line.append(key, value, name)
    box.appendChild(line)
  }
  return box
}

/** The same data as a table, for screen readers and for anyone who wants the numbers. */
function ChartTable({
  series,
  hourly,
  valueFormat,
}: {
  series: ChartSeries[]
  hourly: boolean
  valueFormat: (v: number) => string
}) {
  const times = [...new Set(series.flatMap((s) => s.points.map((p) => p[0])))].sort((a, b) => b - a)
  const lookup = series.map((s) => new Map(s.points.map((p) => [p[0], p[1]])))
  const shown = times.slice(0, 60)
  return (
    <details className="t-small text-ink-3">
      <summary className="cursor-pointer select-none hover:text-ink">View as table</summary>
      <div className="mt-2 max-h-64 overflow-auto rounded-lg border border-line">
        <table className="w-full border-collapse text-left tabular-nums">
          <thead className="sticky top-0 bg-subtle">
            <tr>
              <th className="px-3 py-1.5 font-medium">Time (UTC)</th>
              {series.map((s) => (
                <th key={s.name} className="px-3 py-1.5 text-right font-medium">
                  {s.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((t) => (
              <tr key={t} className="border-t border-line">
                <td className="px-3 py-1">{hourly ? fmtDateTime(t / 1000) : fmtDate(t / 1000)}</td>
                {lookup.map((values, i) => {
                  const v = values.get(t)
                  return (
                    <td key={series[i].name} className="px-3 py-1 text-right text-ink-2">
                      {typeof v === 'number' ? valueFormat(v) : 'no reading'}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {times.length > shown.length ? <p className="mt-1">Newest {shown.length} rows shown. Export the CSV for all of them.</p> : null}
    </details>
  )
}
