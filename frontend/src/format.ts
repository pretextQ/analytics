import type { MetricSpec, Product } from './api'

const count = new Intl.NumberFormat('en-US')
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 })
const percentPoints = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })

export const periodText = ({ start, end }: { start: string; end: string }) => start + ' 至 ' + end
export const ratioText = (value: number) => percent.format(value)
export const productName = (product: Product) => product.title || product.entity

/**
 * Render a metric in its declared unit.
 *
 * Imported money is integer cents, but a derived average (average order value,
 * price per unit) is fractional cents, so the tail is rounded rather than
 * truncated — otherwise $29.1535 would print as $29.15 with a wrong cent.
 */
export function metricText(spec: MetricSpec | undefined, value: number | null) {
  if (value === null || value === undefined) return '—'
  if (spec?.kind === 'money') {
    const rounded = Math.round(Math.abs(value))
    return (value < 0 ? '−' : '') + '$' + count.format(Math.floor(rounded / 100)) + '.'
      + String(rounded % 100).padStart(2, '0')
  }
  if (spec?.kind === 'ratio') return ratioText(value)
  if (!Number.isInteger(value)) return count.format(Number(value.toFixed(2)))
  return count.format(value)
}

export function signedText(spec: MetricSpec | undefined, value: number | null) {
  if (value === null || value === undefined) return '—'
  const prefix = value > 0 ? '+' : value < 0 ? '−' : ''
  const magnitude = Math.abs(value)
  return prefix + (spec?.kind === 'ratio'
    ? percentPoints.format(magnitude * 100) + ' 个百分点'
    : metricText(spec, magnitude))
}

export function relativeText(change: { relative: number | null }) {
  if (change.relative === null) return '—'
  return (change.relative > 0 ? '+' : change.relative < 0 ? '−' : '') + ratioText(Math.abs(change.relative))
}

export const changeTone = (change: { absolute: number | null }) => (change.absolute ?? 0) < 0 ? 'down'
  : (change.absolute ?? 0) > 0 ? 'up' : 'neutral'

/** A change as amount plus rate, e.g. "+$1,200.00 · +12.5%"; dashes when unavailable. */
export function changeText(spec: MetricSpec | undefined, change: { absolute: number | null; relative: number | null }) {
  if (change.absolute === null) return '—'
  const amount = signedText(spec, change.absolute)
  return change.relative === null ? amount : amount + ' · ' + relativeText(change)
}

/** Keep Chinese prose from running into an ASCII-ending label such as 子 ASIN. */
export function inlineLabel(label: string) {
  return /[A-Za-z0-9]$/.test(label) ? label + ' ' : label
}

export const presenceText: Record<Product['presence'], string> = {
  both: '两期均有',
  current_only: '仅本期',
  previous_only: '仅对照期',
}

/** Pick the spec for a metric key, falling back to a plain count. */
export const specOf = (specs: MetricSpec[], key: string) => specs.find(spec => spec.key === key)
