import { useEffect, useMemo, useRef } from 'react'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { AriaComponent, GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { init, use } from 'echarts/core'
import type { EChartsType } from 'echarts/core'
import type { EChartsOption } from 'echarts'
import { CanvasRenderer } from 'echarts/renderers'
import type { MetricKind, MetricSpec, Product, Trend } from './api'
import { changeText, metricText, productName, signedText } from './format'

use([BarChart, LineChart, PieChart, AriaComponent, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])

const green = '#1e40af'
const lightGreen = '#93b4f5'
const red = '#b91c1c'
const accent = '#d97706'
const palette = ['#1e40af', '#3b82f6', '#7c9ff0', '#a8bfee', '#94a3b8', '#64748b', '#c7d4ea', '#dbe3ef']
const textStyle = { fontFamily: '"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", sans-serif', color: '#55647a' }
const tooltip = { confine: true, renderMode: 'richText' as const, backgroundColor: '#101d3d',
  borderWidth: 0, padding: [8, 11], textStyle: { color: '#eaf0fb', fontSize: 12, lineHeight: 18 } }
const grid = { left: 8, right: 16, bottom: 8, top: 18, containLabel: true }
const valueAxis = { type: 'value' as const, axisLabel: { color: '#78879e', fontSize: 11 },
  splitLine: { lineStyle: { color: '#e9eef6' } } }
const axisLine = { lineStyle: { color: '#d9e2ee' } }
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })

function categoryAxis(products: Product[]) {
  const labels = new Map(products.map(product => [product.entity, productName(product)]))
  return { type: 'category' as const, inverse: true, data: products.map(p => p.entity),
    axisLabel: { formatter: (entity: string) => labels.get(entity) ?? entity, width: 100, overflow: 'truncate' as const },
    axisTick: { show: false }, axisLine }
}

/** Format a value-axis tick according to the metric kind. */
function axisLabel(kind: MetricKind | undefined) {
  if (kind === 'money') {
    return (value: number) => (value < 0 ? '−' : '') + '$' + compact.format(Math.abs(value) / 100)
  }
  if (kind === 'ratio') return (value: number) => compact.format(value * 100) + '%'
  return '{value}'
}

function metricValueFormatter(spec: MetricSpec | undefined) {
  return (value: unknown) => metricText(spec, typeof value === 'number' && Number.isFinite(value) ? value : null)
}

type ChartProps = { option: EChartsOption; label: string; onProduct: (entity: string) => void }

function Chart({ option, label, onProduct }: ChartProps) {
  const container = useRef<HTMLDivElement>(null)
  const instance = useRef<EChartsType>()
  const select = useRef(onProduct)
  select.current = onProduct

  useEffect(() => {
    if (!container.current) return
    const chart = init(container.current)
    instance.current = chart
    chart.on('click', (event) => {
      const data = event.data as { entity?: string } | undefined
      if (data?.entity) select.current(data.entity)
    })
    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(container.current)
    return () => {
      observer.disconnect()
      chart.dispose()
      instance.current = undefined
    }
  }, [])

  useEffect(() => {
    const defaults = { aria: { enabled: true }, textStyle, animation: false }
    instance.current?.setOption(option.baseOption
      ? { ...option, baseOption: { ...defaults, ...option.baseOption } }
      : { ...defaults, ...option }, true)
  }, [option])

  return <div className="chart" role="img" aria-label={label} data-chart-label={label} ref={container} />
}

export function ChangeChart({ rows: provided, metric, spec, entityLabel, onProduct }: {
  rows: Product[]
  metric: string
  spec?: MetricSpec
  entityLabel: string
  onProduct: ChartProps['onProduct']
}) {
  const option = useMemo<EChartsOption>(() => {
    const rows = [...provided].sort((a, b) =>
      Math.abs(b.changes[metric]?.absolute ?? 0) - Math.abs(a.changes[metric]?.absolute ?? 0),
    ).slice(0, 8)
    return {
      tooltip: { ...tooltip, trigger: 'item', valueFormatter: (value) => signedText(spec, Number(value)) },
      grid,
      xAxis: { ...valueAxis, axisLabel: { ...valueAxis.axisLabel, formatter: axisLabel(spec?.kind) } },
      yAxis: categoryAxis(rows),
      series: [{
        type: 'bar', barMaxWidth: 20,
        data: rows.map(product => {
          const delta = product.changes[metric]?.absolute ?? 0
          return { value: delta, name: productName(product), entity: product.entity,
            itemStyle: { color: delta < 0 ? red : green, borderRadius: 3 } }
        }),
      }],
    }
  }, [provided, metric, spec, entityLabel])
  return <Chart label={'各' + entityLabel + '的两期' + (spec?.label ?? metric) + '变化条形图'} onProduct={onProduct} option={option} />
}

/** Multi-period trend: one metric across consecutive stored periods. */
export function MultiPeriodChart({ trend, spec, baseline }: {
  trend: Trend
  spec?: MetricSpec
  baseline: Trend['baseline']
}) {
  const option = useMemo<EChartsOption>(() => {
    const labels = trend.periods.map(point => point.start.slice(5).replace('-', '/'))
    const format = (value: unknown) =>
      metricText(spec, typeof value === 'number' && Number.isFinite(value) ? value : null)
    return {
      tooltip: {
        ...tooltip,
        trigger: 'axis',
        formatter: (params: unknown) => {
          const list = params as { dataIndex: number }[]
          const point = trend.periods[list[0]?.dataIndex ?? 0]
          if (!point) return ''
          return [
            point.start + ' 至 ' + point.end,
            (spec?.label ?? trend.metric) + '：' + format(point.value),
            baseline === 'first'
              ? '对比最早一期：' + changeText(spec, point.baseline_change)
              : '环比：' + changeText(spec, point.change),
            '来源：' + point.filename,
          ].join('\n')
        },
      },
      grid: { ...grid, top: 30 },
      xAxis: {
        type: 'category' as const,
        data: labels,
        boundaryGap: false,
        axisTick: { show: false },
        axisLine,
        axisLabel: { color: '#78879e', fontSize: 11 },
      },
      yAxis: { ...valueAxis, axisLabel: { ...valueAxis.axisLabel, formatter: axisLabel(spec?.kind) } },
      series: [{
        type: 'line' as const,
        name: spec?.label ?? trend.metric,
        symbolSize: 8,
        connectNulls: false,
        lineStyle: { width: 2, color: green },
        itemStyle: { color: green },
        areaStyle: { color: 'rgba(51, 115, 91, 0.08)' },
        data: trend.periods.map(point => point.value),
      }],
    }
  }, [trend, spec, baseline])

  return <Chart option={option} label="多期趋势折线图" onProduct={() => undefined} />
}
export function CompositionChart({ rows, other, total: reportedTotal, metric, spec, onProduct }: {
  rows: Product[]
  /** Current-period value summed over the entities outside the top rows. */
  other?: number
  /** Current-period value summed over every entity. */
  total?: number | null
  metric: string
  spec?: MetricSpec
  onProduct: ChartProps['onProduct']
}) {
  const { option, total, empty } = useMemo(() => {
    const key = metric
    const sorted = [...rows].filter(p => (p.current[key] ?? 0) > 0)
      .sort((a, b) => (b.current[key] ?? 0) - (a.current[key] ?? 0))
    const top = sorted.slice(0, 5).map(p => ({ name: p.entity, value: p.current[key] ?? 0, entity: p.entity }))
    const remaining = other ?? 0
    const names = new Map(sorted.map(p => [p.entity, productName(p)]))
    const label = (name: string) => names.get(name) ?? name
    const values = remaining > 0 ? [...top, { name: '其他商品', value: remaining }] : top
    const sum = reportedTotal ?? sorted.reduce((acc, p) => acc + (p.current[key] ?? 0), 0)
    const chartOption: EChartsOption = {
      baseOption: {
        color: palette,
        legend: { type: 'scroll', orient: 'vertical', right: 1, top: 'middle', width: '40%', icon: 'circle',
          selectedMode: false, formatter: label, textStyle: { color: textStyle.color, width: 110, overflow: 'truncate' } },
        tooltip: { ...tooltip, trigger: 'item', formatter: (parameter) => {
          if (Array.isArray(parameter) || !parameter.name) return ''
          return label(parameter.name) + '\n' + metricText(spec, Number(parameter.value)) + ' · ' + parameter.percent + '%'
        } },
        series: [{
          type: 'pie', radius: ['48%', '74%'], center: ['30%', '50%'], data: values,
          label: { show: false },
          itemStyle: { borderColor: '#fff', borderWidth: 2 },
          emphasis: { scale: true, scaleSize: 4 },
        }],
      },
      media: [{
        query: { maxWidth: 420 },
        option: {
          legend: { orient: 'horizontal', left: 'center', right: 'auto', top: 'auto', bottom: 0, width: '92%' },
          series: [{ center: ['50%', '44%'] }],
        },
      }],
    }
    return { option: chartOption, total: sum, empty: values.length === 0 }
  }, [rows, other, reportedTotal, metric, spec])
  if (empty) return <div className="chart-empty">本期暂无可展示的构成数据</div>
  return <div className="composition">
    <Chart label={'本期' + (spec?.label ?? metric) + '构成环形图'} onProduct={onProduct} option={option} />
    <div className="composition-total"><small>本期合计</small><strong>{metricText(spec, total)}</strong></div>
  </div>
}

export function CompareChart({ rows: provided, metric, spec, entityLabel, onProduct }: {
  rows: Product[]
  metric: string
  spec?: MetricSpec
  entityLabel: string
  onProduct: ChartProps['onProduct']
}) {
  const key = metric
  const option = useMemo<EChartsOption>(() => {
    const rows = [...provided].sort((a, b) => (b.current[key] ?? 0) - (a.current[key] ?? 0)).slice(0, 8)
    const makeData = (period: 'current' | 'previous') =>
      rows.map(p => ({ name: productName(p), value: p[period][key] ?? null, entity: p.entity }))
    return {
      color: [lightGreen, green],
      grid: { ...grid, bottom: 28 },
      legend: { bottom: 1 },
      tooltip: { ...tooltip, trigger: 'axis', triggerOn: 'mousemove',
        valueFormatter: metricValueFormatter(spec) },
      xAxis: { ...valueAxis, axisLabel: { ...valueAxis.axisLabel, formatter: axisLabel(spec?.kind) } },
      yAxis: categoryAxis(rows),
      series: [
        { name: '对照期', type: 'bar', barMaxWidth: 15, data: makeData('previous') },
        { name: '本期', type: 'bar', barMaxWidth: 15, data: makeData('current') },
      ],
    }
  }, [provided, metric, spec, entityLabel])
  return <Chart label={'按' + entityLabel + '对比两期' + (spec?.label ?? metric) + '的条形图'} onProduct={onProduct} option={option} />
}

export function DualAxisChart({ days, left, right, leftSpec, rightSpec, label }: {
  days: string[]
  left: (number | null)[]
  right: (number | null)[]
  leftSpec?: MetricSpec
  rightSpec?: MetricSpec
  label: string
}) {
  const option = useMemo<EChartsOption>(() => ({
    grid: { ...grid, top: 40, bottom: 30, right: 62, left: 10 },
    legend: { bottom: 0, itemWidth: 16, itemHeight: 8, data: [leftSpec?.label ?? '左', rightSpec?.label ?? '右'] },
    tooltip: { ...tooltip, trigger: 'axis' },
    xAxis: { type: 'category', boundaryGap: false, data: days,
      axisLabel: { color: '#78879e', fontSize: 11, formatter: (value: string) => value.slice(5) },
      axisTick: { show: false }, axisLine },
    yAxis: [
      { type: 'value', name: leftSpec?.label, nameGap: 11,
        nameTextStyle: { color: '#55647a', fontSize: 11, align: 'left' },
        axisLabel: { color: '#78879e', fontSize: 11, formatter: axisLabel(leftSpec?.kind) },
        splitLine: { lineStyle: { color: '#e9eef6' } } },
      { type: 'value', name: rightSpec?.label, nameGap: 11,
        nameTextStyle: { color: '#b07a1e', fontSize: 11, align: 'right' },
        axisLabel: { color: '#b07a1e', fontSize: 11, formatter: axisLabel(rightSpec?.kind) }, splitLine: { show: false } },
    ],
    series: [
      { name: leftSpec?.label ?? '左', type: 'line', yAxisIndex: 0, smooth: false,
        tooltip: { valueFormatter: metricValueFormatter(leftSpec) },
        symbolSize: 5, lineStyle: { width: 2, color: green }, itemStyle: { color: green }, data: left },
      { name: rightSpec?.label ?? '右', type: 'line', yAxisIndex: 1, smooth: false,
        tooltip: { valueFormatter: metricValueFormatter(rightSpec) },
        symbolSize: 5, lineStyle: { width: 2, color: accent, type: 'dashed' },
        itemStyle: { color: accent }, data: right },
    ],
  }), [days, left, right, leftSpec, rightSpec])
  return <Chart label={label} option={option} onProduct={() => {}} />
}

type TrendPeriod = {
  start: string
  days: string[]
  values: (number | null)[]
}

const dayMs = 86_400_000

function trendValues(days: string[], values: (number | null)[], shift = 0) {
  // ISO calendar dates parse at UTC midnight, so local clock shifts cannot move a point to another day.
  return new Map(days.map((day, index) => [Date.parse(day) + shift, values[index]]))
}

export function TrendChart({ current, previous, spec }: {
  current: TrendPeriod
  previous?: TrendPeriod
  spec?: MetricSpec
}) {
  const { start, days: currentDays, values: currentData } = current
  const { start: previousStart, days: previousDays, values: previousData } = previous ?? {}
  const option = useMemo<EChartsOption>(() => {
    const currentValues = trendValues(currentDays, currentData)
    const previousValues = previousStart && previousDays && previousData
      ? trendValues(previousDays, previousData, Date.parse(start) - Date.parse(previousStart))
      : new Map<number, number | null>()
    const observed = [...new Set([...currentValues.keys(), ...previousValues.keys()])].sort((a, b) => a - b)
    const days = observed.flatMap((day, index) => {
      // A single null point breaks both lines when neither period has data for a run of days.
      const firstMissing = (observed[index - 1] ?? day) + dayMs
      return firstMissing < day ? [firstMissing, day] : [day]
    })
    const encode = { x: 0, y: 1, tooltip: 1 }
    const series: EChartsOption['series'] = [{
      name: '本期', type: 'line', smooth: false, showSymbol: days.length <= 14,
      symbolSize: 6, lineStyle: { width: 2, color: green }, itemStyle: { color: green },
      areaStyle: { color: 'rgba(51,115,91,.10)' },
      encode, data: days.map(day => [day, currentValues.get(day) ?? null]),
    }]
    if (previousValues.size) {
      series.push({
        name: '对照期', type: 'line', smooth: false, showSymbol: false,
        lineStyle: { width: 1.5, color: lightGreen, type: 'dashed' }, itemStyle: { color: lightGreen },
        encode, data: days.map(day => [day, previousValues.get(day) ?? null]),
      })
    }
    return {
      color: [green, lightGreen], useUTC: true,
      grid: { ...grid, bottom: 26, left: 8, right: 18, top: 22 },
      legend: previousValues.size ? { bottom: 0 } : undefined,
      tooltip: { ...tooltip, trigger: 'axis', valueFormatter: metricValueFormatter(spec) },
      xAxis: { type: 'time', minInterval: dayMs,
        axisLabel: { color: '#78879e', fontSize: 11, formatter: '{MM}-{dd}' },
        axisTick: { show: false }, axisLine },
      yAxis: { ...valueAxis, axisLabel: { ...valueAxis.axisLabel, formatter: axisLabel(spec?.kind) } },
      series,
    }
  }, [start, currentDays, currentData, previousStart, previousDays, previousData, spec])
  return <Chart label={'按日期的' + (spec?.label ?? '指标') + '趋势折线图'} onProduct={() => {}} option={option} />
}
