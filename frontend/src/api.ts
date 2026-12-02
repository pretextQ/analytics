export type DatePeriod = { start: string; end: string }
export type Period = DatePeriod & { filename: string; row_count: number }
export type PeriodKey = 'current' | 'previous'
export type Field = { key: string; label: string; header: string | null; required: boolean }
export type Metric = 'sales_cents' | 'units' | 'sessions' | 'conversion'
export type ChartMetric = 'sales' | 'units'
export type ChartType = 'bar' | 'pie'
export type Metrics = {
  sales_cents: number
  units: number
  sessions: number
  conversion: number | null
}
export type Change = { absolute: number | null; relative: number | null }
export type Comparison = Record<PeriodKey, Metrics> & { changes: Record<Metric, Change> }
export type Product = Comparison & {
  asin: string
  title: string
  parent_asin: string | null
  presence: 'both' | 'current_only' | 'previous_only'
  observations: string[]
  suggestions: string[]
}
export type ChartConfig = { explore_metric: ChartMetric; explore_chart: ChartType }
export type DashboardConfig = ChartConfig & {
  rules_version: string
  metric_definitions: Record<'sales' | 'units' | 'sessions' | 'conversion', string>
}
export type DashboardSummary = {
  id: string
  created_at: string
  name: string
  template: string
  site: string
  currency: string
  is_demo: boolean
  periods: Record<PeriodKey, Period>
}
type Report = Omit<DashboardSummary, 'id' | 'created_at'> & {
  fields: Record<PeriodKey, Field[]>
  warnings: string[]
  config: DashboardConfig
  analysis: {
    totals: Comparison
    products: Product[]
    declines: Product[]
    period_days: number
  }
}
export type Dashboard = Report & Pick<DashboardSummary, 'id' | 'created_at'>
export type Preview = Report & { preview_id: string }

type Issue = { period?: string; row?: number; field?: string; message: string }

export class ApiError extends Error {
  constructor(message: string, readonly issues: Issue[] = []) {
    super(message)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch('/api' + path, init).catch(() => {
    throw new ApiError('无法连接本地服务，请确认后端已启动。')
  })
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    const detail = data?.detail
    if (typeof detail === 'string') throw new ApiError(detail)
    if (detail && !Array.isArray(detail)) throw new ApiError(detail.message, detail.errors)
    throw new ApiError('本地服务无法完成请求，请确认后端已启动后重试。')
  }
  return data as T
}

function json(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

export const api = {
  list: () => request<{ dashboards: DashboardSummary[] }>('/dashboards'),
  dashboard: (id: string) => request<Dashboard>('/dashboards/' + encodeURIComponent(id)),
  preview: (body: FormData) => request<Preview>('/preview', { method: 'POST', body }),
  demo: () => request<Preview>('/preview/demo', { method: 'POST' }),
  save: (preview: Preview, name: string) => request<Dashboard>('/dashboards', json('POST', {
    preview_id: preview.preview_id,
    name: name.trim() || preview.name,
    config: { explore_metric: preview.config.explore_metric, explore_chart: preview.config.explore_chart },
  })),
  configure: (id: string, config: ChartConfig) => request<Dashboard>(
    '/dashboards/' + encodeURIComponent(id) + '/config', json('PATCH', config),
  ),
  rename: (id: string, name: string) => request<Dashboard>(
    '/dashboards/' + encodeURIComponent(id), json('PATCH', { name }),
  ),
}
