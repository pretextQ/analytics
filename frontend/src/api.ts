export type DatePeriod = { start: string; end: string }
export type Period = DatePeriod & { filename: string; row_count: number; grain?: 'daily' | 'period'; days?: number }
export type PeriodKey = 'current' | 'previous'
export type Field = { key: string; label: string; header: string | null; required: boolean }
export type MetricKind = 'money' | 'count' | 'ratio'
export type MetricSpec = { key: string; label: string; kind: MetricKind; ratio: boolean }
export type Metrics = Record<string, number | null>
export type Change = { absolute: number | null; relative: number | null }
export type Comparison = Record<PeriodKey, Metrics> & { changes: Record<string, Change> }
export type Product = Comparison & {
  entity: string
  title: string
  parent_asin: string | null
  presence: 'both' | 'current_only' | 'previous_only'
  snapshot_dates?: Record<PeriodKey, string | null>
  observations: string[]
  suggestions: string[]
}
export type AnalysisSummary = {
  entities: number
  metric?: string
  primary_metric: string
  decline_count: number
  decline_loss: number
  declines: Product[]
  change_top: Product[]
  composition: { top: Product[]; other: number; total: number | null }
}
export type ChartConfig = { explore_metric: string; explore_chart: 'bar' | 'pie' }
export type DashboardConfig = ChartConfig & {
  rules_version: string
  metric_labels: Record<string, string>
  metric_definitions: Record<string, string>
  explore_metrics: string[]
  composition_metrics: string[]
}
export type DashboardSummary = {
  id: string
  created_at: string
  name: string
  template: string
  site: string
  currency: string
  is_demo: boolean
  linkable: boolean
  entity_key?: string | null
  periods: Record<PeriodKey, Period>
}
type Report = Omit<DashboardSummary, 'id' | 'created_at' | 'linkable'> & {
  fields: Record<PeriodKey, Field[]>
  warnings: string[]
  config: DashboardConfig
  metrics: MetricSpec[]
  entity: { key: string; label: string }
  template_name: string
  category: string
  aggregation: 'sum' | 'last'
  analysis: {
    totals: Comparison
    summary: AnalysisSummary
    period_days: number
    primary_metric: string
    timeseries: {
      available: boolean
      days: string[]
      series: Record<string, (number | null)[]>
      previous?: {
        days: string[]
        series: Record<string, (number | null)[]>
      }
    }
  }
}
export type Dashboard = Report & Pick<DashboardSummary, 'id' | 'created_at' | 'linkable'>
export type Preview = Report & { preview_id: string; template_key: string }
export type TemplateInfo = {
  key: string
  name: string
  site: string
  currency: string
  /** Group label used by the picker; one deployment can hold several sources. */
  category: string
  description: string
  /** Whether the template ships sample files for the demo button. */
  demo: boolean
  metrics: MetricSpec[]
  fields: { key: string; label: string; required: boolean; header: string }[]
}

/** Group templates by category, keeping the server's order inside each group. */
export function groupTemplates(templates: TemplateInfo[]) {
  const groups = new Map<string, TemplateInfo[]>()
  for (const item of templates) {
    const list = groups.get(item.category) ?? []
    list.push(item)
    groups.set(item.category, list)
  }
  return [...groups.entries()].map(([category, items]) => ({ category, items }))
}

export type EntityQuery = {
  search?: string
  presence?: 'all' | 'decline' | 'current_only' | 'previous_only'
  sort?: 'current' | 'change' | 'relative' | 'entity' | 'title'
  direction?: 'asc' | 'desc'
  metric?: string | null
  offset?: number
  limit?: number
}
export type EntityPage = {
  items: Product[]
  total: number
  offset: number
  limit: number
  metric: string
  presence: EntityQuery['presence']
  search: string
  sort: EntityQuery['sort']
  direction: 'asc' | 'desc'
  declines: number
  primary_metric: string
}

export type Batch = {
  id: string
  template: string
  template_name: string
  /** Source group of the template, used to group the library list. */
  category: string
  site: string
  currency: string
  start: string
  end: string
  filename: string
  row_count: number
  is_demo: boolean
  created_at: string
}
export type TrendPoint = {
  batch_id: string
  start: string
  end: string
  filename: string
  row_count: number
  totals: Metrics
  value: number | null
  change: Change
  baseline_change: Change
}
export type Trend = {
  template: string
  template_name: string
  site: string
  currency: string
  metric: string
  baseline: 'previous' | 'first'
  requested: number
  notes: string[]
  metrics: MetricSpec[]
  ratios: MetricSpec[]
  periods: TrendPoint[]
  summary: {
    count: number
    first: string | null
    last: string | null
    min: number | null
    max: number | null
    total: number | null
  }
}
export type LinkSummary = { id: string; dashboard_id: string; name: string; template: string }
export type Joined = {
  left: Dashboard
  right: Dashboard
  join: {
    entities: string[]
    days: string[]
    pairs: Record<string, { day: string; site?: string; left: number | null; right: number | null }[]>
    matched: number
    left_only: number
    right_only: number
    left_metric: string
    right_metric: string
    left_site?: string
    right_site?: string
    site_mismatch?: boolean
    left_label: MetricSpec
    right_label: MetricSpec
  }
}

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

/** Fetch a file and hand it to the browser as a download. */
async function download(path: string, init?: RequestInit): Promise<void> {
  const response = await fetch('/api' + path, init).catch(() => {
    throw new ApiError('无法连接本地服务，请确认后端已启动。')
  })
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    const detail = data?.detail
    if (typeof detail === 'string') throw new ApiError(detail)
    if (detail && !Array.isArray(detail)) throw new ApiError(detail.message, detail.errors)
    throw new ApiError('无法导出文件，请重试。')
  }
  const blob = await response.blob()
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const encoded = /filename\*=UTF-8''([^;]+)/.exec(disposition)?.[1]
  const plain = /filename="([^"]+)"/.exec(disposition)?.[1]
  const name = encoded ? decodeURIComponent(encoded) : plain ?? 'export.csv'
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  document.body.append(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

export const api = {
  list: () => request<{ dashboards: DashboardSummary[] }>('/dashboards'),
  dashboard: (id: string) => request<Dashboard>('/dashboards/' + encodeURIComponent(id)),
  templates: () => request<{ templates: TemplateInfo[] }>('/templates'),
  preview: (body: FormData) => request<Preview>('/preview', { method: 'POST', body }),
  demo: (template?: string) => request<Preview>('/preview/demo' + (template ? '?template=' + encodeURIComponent(template) : ''), { method: 'POST' }),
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
  summary: (id: string, metric?: string) => request<AnalysisSummary>(
    '/dashboards/' + encodeURIComponent(id) + '/summary', json('POST', metric ? { metric } : {}),
  ),
  entities: (id: string, query: EntityQuery) => request<EntityPage>(
    '/dashboards/' + encodeURIComponent(id) + '/entities', json('POST', query),
  ),
  entity: (id: string, entity: string) => request<Product>(
    '/dashboards/' + encodeURIComponent(id) + '/entity?' + new URLSearchParams({ entity }),
  ),
  exportComparison: (id: string, query: EntityQuery) => download(
    '/dashboards/' + encodeURIComponent(id) + '/export', json('POST', query),
  ),
  exportJoined: (id: string, other: string) => download(
    '/dashboards/' + encodeURIComponent(id) + '/joined/' + encodeURIComponent(other) + '/export',
  ),
  batches: () => request<{ batches: Batch[] }>('/batches'),
  importBatch: (body: FormData) => request<Batch>('/batches/import', { method: 'POST', body }),
  saveBatch: (previewId: string, period: PeriodKey) => request<Batch>('/batches', json('POST', {
    preview_id: previewId, period,
  })),
  fromBatches: (current: string, previous: string, name: string) => request<Dashboard>(
    '/dashboards/from-batches', json('POST', {
      current_batch: current, previous_batch: previous, name: name.trim() || undefined,
    }),
  ),
  trend: (endBatch: string, periods: 4 | 12, metric: string, baseline: 'previous' | 'first') =>
    request<Trend>('/batches/trend', json('POST', {
      end_batch: endBatch, periods, metric, baseline,
    })),
  links: (id: string) => request<{ links: LinkSummary[] }>('/dashboards/' + encodeURIComponent(id) + '/links'),
  link: (id: string, other: string) => request<{ id: string }>(
    '/dashboards/' + encodeURIComponent(id) + '/links', json('POST', { dashboard_id: other }),
  ),
  unlink: (linkId: string) => fetch('/api/links/' + encodeURIComponent(linkId), { method: 'DELETE' })
    .then(response => { if (!response.ok) throw new ApiError('无法解除关联。') }),
  joined: (id: string, other: string) => request<Joined>(
    '/dashboards/' + encodeURIComponent(id) + '/joined/' + encodeURIComponent(other),
  ),
}
