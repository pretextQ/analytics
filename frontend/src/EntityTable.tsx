import { useEffect, useId, useState } from 'react'
import type { EntityPage, EntityQuery, MetricSpec, Product } from './api'
import { api } from './api'
import { ErrorNotice } from './ImportFlow'
import { changeTone, metricText, presenceText, productName, relativeText, signedText } from './format'

type Filter = NonNullable<EntityQuery['presence']>
type Sort = NonNullable<EntityQuery['sort']>

const filters: { value: Filter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'decline', label: '下滑' },
  { value: 'current_only', label: '仅本期' },
  { value: 'previous_only', label: '仅对照期' },
]

const sortOptions: { value: Sort; label: string }[] = [
  { value: 'current', label: '本期值' },
  { value: 'change', label: '变化量' },
  { value: 'relative', label: '变化率' },
  { value: 'title', label: '名称' },
  { value: 'entity', label: '编号' },
]

const pageSize = 50

function EntityRow({ product, specs, primary, onProduct }: {
  product: Product
  specs: MetricSpec[]
  primary: MetricSpec | undefined
  onProduct: (entity: string) => void
}) {
  const secondary = specs.slice(1)
  return <tr>
    <th scope="row">
      <button className="text-link product-link" onClick={() => onProduct(product.entity)}>{productName(product)}</button>
      <small>{product.entity}</small>
    </th>
    <td><span className={'chip ' + (product.presence === 'both' ? '' : 'subtle-warn')}>{presenceText[product.presence]}</span></td>
    <td className="number">{primary && metricText(primary, product.previous[primary.key])}
      {product.snapshot_dates && <small>快照 {product.snapshot_dates.previous ?? '无记录'}</small>}</td>
    <td className="number">{primary && metricText(primary, product.current[primary.key])}
      {product.snapshot_dates && <small>快照 {product.snapshot_dates.current ?? '无记录'}</small>}</td>
    <td className={'number ' + (primary ? changeTone(product.changes[primary.key]) : '')}>
      {primary && signedText(primary, product.changes[primary.key].absolute)}
      <small>{primary && relativeText(product.changes[primary.key])}</small></td>
    {secondary.map(spec => <td className="number" key={spec.key}>{metricText(spec, product.current[spec.key])}</td>)}
  </tr>
}

export function EntityTable({ dashboardId, specs, entityLabel, onProduct, version, metric }: {
  dashboardId: string
  specs: MetricSpec[]
  entityLabel: string
  onProduct: (entity: string) => void
  version: string
  /** Metric the table leads with; defaults to the template's first metric. */
  metric?: string
}) {
  const [result, setResult] = useState<{ key: string; page?: EntityPage; error?: Error }>()
  const [search, setSearch] = useState('')
  const [searchQuery, setSearchQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [sort, setSort] = useState<Sort>('current')
  const [direction, setDirection] = useState<'asc' | 'desc'>('desc')
  const [paging, setPaging] = useState({ scope: '', offset: 0 })
  const [reload, setReload] = useState(0)
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<Error>()
  const searchId = useId()
  const sortId = useId()
  const primary = specs.find(spec => spec.key === metric) ?? specs[0]
  const secondary = specs.filter(spec => spec.key !== primary?.key)
  const scope = JSON.stringify([dashboardId, primary?.key, searchQuery, filter, sort, direction])
  const offset = paging.scope === scope ? paging.offset : 0
  const key = JSON.stringify([scope, offset, reload, version])
  const page = result?.key === key ? result.page : undefined
  const error = result?.key === key ? result.error : undefined

  // Debounce typing so a search does not fire one request per keystroke.
  useEffect(() => {
    const timer = setTimeout(() => setSearchQuery(search), 250)
    return () => clearTimeout(timer)
  }, [search])

  useEffect(() => {
    setPaging({ scope, offset: 0 })
  }, [scope])

  useEffect(() => {
    let active = true
    api.entities(dashboardId, {
      search: searchQuery, presence: filter, sort, direction, offset, limit: pageSize, metric: primary?.key,
    }).then(page => {
      if (active) setResult({ key, page })
    }).catch(problem => {
      if (active) setResult({ key, error: problem instanceof Error ? problem : new Error('无法读取明细。') })
    })
    return () => { active = false }
  }, [key, dashboardId, searchQuery, filter, sort, direction, offset, primary?.key])

  async function exportAll() {
    setExporting(true)
    setExportError(undefined)
    try {
      await api.exportComparison(dashboardId, {
        search: searchQuery, presence: filter, sort, direction, metric: primary?.key,
      })
    } catch (problem) {
      setExportError(problem instanceof Error ? problem : new Error('无法导出文件。'))
    } finally {
      setExporting(false)
    }
  }

  const total = page?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / pageSize))
  const currentPage = Math.floor((page?.offset ?? 0) / pageSize) + 1
  const searchPending = search !== searchQuery

  return <section className="card">
    <div className="panel-heading">
      <h2>{entityLabel} 明细</h2>
      <span className="chip">共 {total} 个{entityLabel}</span>
    </div>
    <p>按{entityLabel}对齐。搜索、筛选和排序只作用于这张明细表，顶部合计与归因仍基于两期完整报表。</p>
    <div className="entity-controls">
      <label htmlFor={searchId}>{entityLabel}或名称
        <input id={searchId} type="search" value={search} placeholder={'搜索' + entityLabel + '、商品名称或广告活动'}
          onChange={event => setSearch(event.target.value)} />
      </label>
      <div className="segmented" aria-label="筛选">
        {filters.map(item => <button key={item.value} aria-pressed={filter === item.value}
          onClick={() => setFilter(item.value)}>{item.label}</button>)}
      </div>
      <label htmlFor={sortId}>排序
        <select id={sortId} value={sort} onChange={event => setSort(event.target.value as Sort)}>
          {sortOptions.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
      </label>
      <button className="button" onClick={() => setDirection(value => value === 'desc' ? 'asc' : 'desc')}>
        {direction === 'desc' ? '从高到低 ↓' : '从低到高 ↑'}
      </button>
      <button className="button" disabled={exporting || searchPending || total === 0} onClick={() => void exportAll()}>
        {exporting ? '正在导出…' : '导出 CSV'}
      </button>
    </div>
    {exportError && <ErrorNotice error={exportError} />}
    {error ? <ErrorNotice error={error} /> : page === undefined
      ? <p className="table-note" role="status">正在读取明细…</p>
      : page.items.length === 0
        ? <p className="table-note">没有符合条件的{entityLabel}。</p>
        : <div className="table-wrap">
          <table>
            <thead><tr>
              <th scope="col">{entityLabel}</th><th scope="col">周期覆盖</th>
              <th scope="col" className="number">对照期{primary?.label}</th>
              <th scope="col" className="number">本期{primary?.label}</th>
              <th scope="col" className="number">{primary?.label}变化</th>
              {secondary.map(spec => <th scope="col" className="number" key={spec.key}>本期{spec.label}</th>)}
            </tr></thead>
            <tbody>{page.items.map(product => <EntityRow key={product.entity} product={product}
              specs={[primary, ...secondary].filter((spec): spec is MetricSpec => Boolean(spec))}
              primary={primary} onProduct={onProduct} />)}</tbody>
          </table>
        </div>}
    {pageCount > 1 && <div className="title-actions pager">
      <button className="button" disabled={currentPage === 1}
        onClick={() => setPaging({ scope, offset: Math.max(0, offset - pageSize) })}>上一页</button>
      <span>第 {currentPage} / {pageCount} 页</span>
      <button className="button" disabled={currentPage >= pageCount}
        onClick={() => setPaging({ scope, offset: offset + pageSize })}>下一页</button>
    </div>}
    {error && <div className="title-actions">
      <button className="button" onClick={() => setReload(value => value + 1)}>重试</button>
    </div>}
  </section>
}
