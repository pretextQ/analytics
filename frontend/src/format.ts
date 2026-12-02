import type { Change, DatePeriod, Metric, Product } from './api'

const count = new Intl.NumberFormat('en-US')
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 })
const percentPoints = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })

export const metrics: { key: Metric; label: string; definition: 'sales' | 'units' | 'sessions' | 'conversion' }[] = [
  { key: 'sales_cents', label: '销售额', definition: 'sales' },
  { key: 'units', label: '订购件数', definition: 'units' },
  { key: 'sessions', label: '访问会话', definition: 'sessions' },
  { key: 'conversion', label: '单位会话销量比', definition: 'conversion' },
]

export const periodText = ({ start, end }: DatePeriod) => start + ' 至 ' + end
export const ratioText = (value: number) => percent.format(value)
export const productName = (product: Product) => product.title || product.asin

export function metricText(metric: Metric, value: number | null) {
  if (value === null) return '—'
  if (metric === 'sales_cents') {
    const absolute = Math.abs(value)
    return (value < 0 ? '−' : '') + '$' + count.format(Math.trunc(absolute / 100)) + '.'
      + String(absolute % 100).padStart(2, '0')
  }
  if (metric === 'conversion') return ratioText(value)
  return count.format(value)
}

export function signedText(metric: Metric, value: number | null) {
  if (value === null) return '—'
  const prefix = value > 0 ? '+' : value < 0 ? '−' : ''
  const magnitude = Math.abs(value)
  return prefix + (metric === 'conversion'
    ? percentPoints.format(magnitude * 100) + ' 个百分点'
    : metricText(metric, magnitude))
}

export function relativeText(change: Change) {
  if (change.relative === null) return '—'
  return (change.relative > 0 ? '+' : change.relative < 0 ? '−' : '') + ratioText(Math.abs(change.relative))
}

export const changeTone = (change: Change) => (change.absolute ?? 0) < 0 ? 'down'
  : (change.absolute ?? 0) > 0 ? 'up' : 'neutral'

export const presenceText: Record<Product['presence'], string> = {
  both: '两期均有',
  current_only: '仅本期',
  previous_only: '仅对照期',
}
