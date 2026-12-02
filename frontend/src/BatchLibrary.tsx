import { useEffect, useId, useState } from 'react'
import type { Batch, Dashboard, MetricSpec, Preview, TemplateInfo, Trend } from './api'
import { api } from './api'
import { MultiPeriodChart } from './Charts'
import { ErrorNotice } from './ImportFlow'
import { changeText, changeTone, metricText, periodText } from './format'

/** Metric list for one template, fetched once and cached for the trend picker. */
const metricCache = new Map<string, MetricSpec[]>()
let templatePromise: Promise<TemplateInfo[]> | undefined

async function trendMetrics(template: string): Promise<MetricSpec[]> {
  const cached = metricCache.get(template)
  if (cached) return cached
  templatePromise ??= api.templates().then(value => value.templates)
  const found = (await templatePromise).find(item => item.key === template)
  const metrics = found ? [...found.metrics] : []
  metricCache.set(template, metrics)
  return metrics
}

/** Fallback used until the metric list for the template has loaded. */
const primaryTrendMetric = (template: string) => metricCache.get(template)?.[0]?.key ?? ''

/** Group stored batches by template so only comparable periods are offered together. */
function groupByTemplate(batches: Batch[]) {
  const groups = new Map<string, Batch[]>()
  for (const batch of batches) {
    const list = groups.get(batch.template) ?? []
    list.push(batch)
    groups.set(batch.template, list)
  }
  return [...groups.entries()]
}

/**
 * Fold the template groups into their source category.
 *
 * Categories and their templates follow the order the server registered them
 * in, not the order the batches happen to arrive in, so the library does not
 * reshuffle itself whenever a new period is imported.
 */
function byCategory(groups: [string, Batch[]][], order: string[]) {
  const rank = (key: string) => {
    const index = order.indexOf(key)
    return index === -1 ? order.length : index
  }
  const categories = new Map<string, [string, Batch[]][]>()
  for (const group of [...groups].sort((a, b) => rank(a[0]) - rank(b[0]))) {
    const category = group[1][0]?.category ?? '其他'
    const list = categories.get(category) ?? []
    list.push(group)
    categories.set(category, list)
  }
  return [...categories.entries()].sort((a, b) => rank(a[1][0]?.[0] ?? '') - rank(b[1][0]?.[0] ?? ''))
}

function BatchPicker({ label, value, options, onChange, exclude }: {
  label: string
  value: string
  options: Batch[]
  onChange: (id: string) => void
  exclude?: string
}) {
  const id = useId()
  return <label htmlFor={id}>{label}
    <select id={id} value={value} onChange={event => onChange(event.target.value)}>
      <option value="">请选择报表</option>
      {options.filter(batch => batch.id !== exclude).map(batch => <option key={batch.id} value={batch.id}>
        {batch.start} 至 {batch.end} · {batch.filename}
      </option>)}
    </select>
  </label>
}

export function BatchLibrary({ onOpen }: { onOpen: (report: Dashboard) => void }) {
  const [batches, setBatches] = useState<Batch[]>()
  const [error, setError] = useState<Error>()
  const [current, setCurrent] = useState('')
  const [previous, setPrevious] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)
  const nameId = useId()

  useEffect(() => {
    let active = true
    setError(undefined)
    api.batches().then(value => { if (active) setBatches(value.batches) })
      .catch(problem => { if (active) setError(problem instanceof Error ? problem : new Error('无法读取报表库。')) })
    return () => { active = false }
  }, [reload])

  const groups = groupByTemplate(batches ?? [])
  // Template registration order keeps the grouped library stable across imports.
  const [templateOrder, setTemplateOrder] = useState<string[]>([])
  useEffect(() => {
    let active = true
    api.templates().then(value => {
      if (active) setTemplateOrder(value.templates.map(item => item.key))
    }).catch(() => {})
    return () => { active = false }
  }, [])
  const chosen = batches?.find(batch => batch.id === current)
  const options = chosen ? (batches ?? []).filter(batch => batch.template === chosen.template) : []

  async function build() {
    if (!current || !previous) return
    setBusy(true)
    setError(undefined)
    try {
      onOpen(await api.fromBatches(current, previous, name))
      setName('')
      setReload(value => value + 1)
    } catch (problem) {
      setError(problem instanceof Error ? problem : new Error('无法生成看板。'))
    } finally {
      setBusy(false)
    }
  }

  return <>
    <header className="page-title">
      <div><h1>报表库</h1>
        <p>每次导入的两期报表都可以单独保存，下一次只需上传新的一期，再从这里选取上一期。</p></div>
    </header>
    {error && <ErrorNotice error={error} />}
    {batches === undefined ? <section className="card" role="status">正在读取报表库…</section>
      : batches.length === 0
        ? <section className="card empty-state">
          <h2>报表库还是空的</h2>
          <p>在「导入 CSV」预览报表后，可以把当期报表存入报表库，供以后对比复用。</p>
        </section>
        : <>
          <section className="card">
            <h2>用两份报表生成看板</h2>
            <p>先选本期，再选同一模板下更早的一期作为对照期。两期必须等长且不重叠。</p>
            <div className="batch-grid">
              <BatchPicker label="本期报表" value={current} options={batches}
                onChange={id => { setCurrent(id); if (id !== current) setPrevious('') }} />
              <BatchPicker label="对照期报表" value={previous} options={options}
                exclude={current} onChange={setPrevious} />
              <label htmlFor={nameId}>看板名称
                <input id={nameId} type="text" maxLength={80} value={name} placeholder="留空则使用模板名称"
                  onChange={event => setName(event.target.value)} />
              </label>
              <button className="button primary" disabled={busy || !current || !previous}
                onClick={() => void build()}>{busy ? '正在生成…' : '生成看板'}</button>
            </div>
          </section>
          <TrendPanel batches={batches} />
          {byCategory(groups, templateOrder).map(([category, templateGroups]) => <section className="card" key={category}>
            <h2>{category}</h2>
            <p>{templateGroups.length} 个模板 · {templateGroups.reduce((sum, group) => sum + group[1].length, 0)} 期</p>
            {templateGroups.map(([template, list]) => <div className="library-group" key={template}>
            <h3>{list[0].template_name}</h3>
            <p>{list.length} 期 · {list[0].site} · {list[0].currency}</p>
            <div className="table-wrap">
              <table>
                <thead><tr><th scope="col">周期</th><th scope="col">来源文件</th>
                  <th scope="col" className="number">行数</th><th scope="col">存入时间</th></tr></thead>
                <tbody>{list.map(batch => <tr key={batch.id}>
                  <th scope="row">{periodText(batch)}{batch.is_demo && <small>示例数据</small>}</th>
                  <td>{batch.filename}</td>
                  <td className="number">{batch.row_count}</td>
                  <td>{batch.created_at.slice(0, 10)}</td>
                </tr>)}</tbody>
              </table>
            </div>
            </div>)}
          </section>)}
        </>}
  </>
}


/** Multi-period trend built from the stored batches of one template. */
export function TrendPanel({ batches }: { batches: Batch[] }) {
  const [end, setEnd] = useState('')
  const [periods, setPeriods] = useState<4 | 12>(4)
  const [metric, setMetric] = useState('')
  const [baseline, setBaseline] = useState<'previous' | 'first'>('previous')
  const [metrics, setMetrics] = useState<MetricSpec[]>([])
  const [trend, setTrend] = useState<Trend>()
  const [error, setError] = useState<Error>()
  const [busy, setBusy] = useState(false)
  const endId = useId()
  const metricId = useId()
  const baselineId = useId()

  const chosen = batches.find(batch => batch.id === end)

  useEffect(() => {
    if (!chosen) { setMetrics([]); return }
    let active = true
    void trendMetrics(chosen.template).then(list => {
      if (!active) return
      setMetrics(list)
      setMetric(current => list.some(item => item.key === current) ? current : (list[0]?.key ?? ''))
    })
    return () => { active = false }
  }, [chosen])

  async function load() {
    if (!end || !metric) return
    setBusy(true)
    setError(undefined)
    try {
      setTrend(await api.trend(end, periods, metric, baseline))
    } catch (problem) {
      setTrend(undefined)
      setError(problem instanceof Error ? problem : new Error('无法读取多期趋势。'))
    } finally {
      setBusy(false)
    }
  }

  const spec = trend
    ? [...trend.metrics, ...trend.ratios].find(item => item.key === trend.metric)
    : undefined

  return <section className="card">
    <h2>多期趋势</h2>
    <p>选一个周期作为结束点，向前取 4 期或 12 期连续报表；对周报就是 4 周或 12 周。遇到缺期或周期长度变化时会在该处截断，并说明截断原因。</p>
    <div className="batch-grid">
      <label htmlFor={endId}>结束周期
        <select id={endId} value={end} onChange={event => {
          setEnd(event.target.value)
          setTrend(undefined)
        }}>
          <option value="">请选择报表</option>
          {batches.map(batch => <option key={batch.id} value={batch.id}>
            {batch.template_name} · {batch.start} 至 {batch.end}
          </option>)}
        </select>
      </label>
      <label htmlFor={metricId}>指标
        <select id={metricId} value={metric} disabled={!chosen}
          onChange={event => setMetric(event.target.value)}>
          {metrics.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
        </select>
      </label>
      <label htmlFor={baselineId}>对比基期
        <select id={baselineId} value={baseline}
          onChange={event => setBaseline(event.target.value === 'first' ? 'first' : 'previous')}>
          <option value="previous">环比（上一个周期）</option>
          <option value="first">对比最早一期</option>
        </select>
      </label>
      <div className="trend-actions">
        <div role="group" aria-label="周期数量">
          {([4, 12] as const).map(count => <button key={count} type="button"
            className={'button' + (periods === count ? ' primary' : '')}
            aria-pressed={periods === count}
            onClick={() => setPeriods(count)}>近 {count} 期</button>)}
        </div>
        <button className="button primary" disabled={busy || !end || !metric}
          onClick={() => void load()}>{busy ? '正在读取…' : '查看趋势'}</button>
      </div>
    </div>
    {error && <ErrorNotice error={error} />}
    {trend && <>
      {trend.notes.map(note => <p className="hint" key={note}>{note}</p>)}
      <div className="trend-summary">
        <span>{trend.summary.count} 个周期</span>
        <span>{trend.summary.first} 至 {trend.summary.last}</span>
        <span>最低 {metricText(spec, trend.summary.min)}</span>
        <span>最高 {metricText(spec, trend.summary.max)}</span>
      </div>
      <MultiPeriodChart trend={trend} spec={spec} />
      <div className="table-wrap">
        <table>
          <thead><tr>
            <th scope="col">周期</th>
            <th scope="col" className="number">{spec?.label ?? trend.metric}</th>
            <th scope="col" className="number">环比</th>
            <th scope="col" className="number">对比最早一期</th>
            <th scope="col">来源文件</th>
          </tr></thead>
          <tbody>{trend.periods.map(point => <tr key={point.batch_id}>
            <th scope="row">{point.start} 至 {point.end}</th>
            <td className="number">{metricText(spec, point.value)}</td>
            <td className={'number ' + changeTone(point.change)}>{changeText(spec, point.change)}</td>
            <td className={'number ' + changeTone(point.baseline_change)}>
              {changeText(spec, point.baseline_change)}</td>
            <td>{point.filename}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </>}
  </section>
}

/** Offer to store a previewed report in the library. */
export function SaveBatchAction({ preview, onSaved }: {
  preview: Preview
  onSaved?: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<string[]>([])
  const [error, setError] = useState<Error>()

  async function store(period: 'current' | 'previous') {
    setBusy(true)
    setError(undefined)
    try {
      await api.saveBatch(preview.preview_id, period)
      setDone(current => [...current, period])
      onSaved?.()
    } catch (problem) {
      setError(problem instanceof Error ? problem : new Error('无法存入报表库。'))
    } finally {
      setBusy(false)
    }
  }

  return <section className="card">
    <h2>存入报表库</h2>
    <p>保存后可在这里复用：下次只上传新的一期，对照期直接从报表库选取。</p>
    {error && <ErrorNotice error={error} />}
    <div className="title-actions">
      <button className="button" disabled={busy || done.includes('current')} onClick={() => void store('current')}>
        {done.includes('current') ? '本期已存入' : '存入本期报表'}
      </button>
      <button className="button" disabled={busy || done.includes('previous')} onClick={() => void store('previous')}>
        {done.includes('previous') ? '对照期已存入' : '存入对照期报表'}
      </button>
    </div>
  </section>
}
