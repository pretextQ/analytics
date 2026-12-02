import { useEffect, useState } from 'react'
import type { ChartConfig, Dashboard, DashboardSummary } from './api'
import { api } from './api'
import { ErrorNotice, ImportFlow } from './ImportFlow'
import { Explore, Overview, ProductDetail } from './ReportViews'

type Page = 'dashboard' | 'import' | 'explore' | 'product'
const nav = [
  { page: 'dashboard', label: '分析看板' },
  { page: 'import', label: '导入 CSV' },
  { page: 'explore', label: '数据探索' },
] as const
const pageLabels = { dashboard: '分析看板', import: '导入 CSV', explore: '数据探索', product: '商品详情' }

function url(page: Page, id?: string, asin?: string) {
  return '#/' + [page, id, asin].filter(Boolean).map(value => encodeURIComponent(value!)).join('/')
}

function readRoute(): { page: Page; id?: string; asin?: string } {
  const [page, id, asin] = window.location.hash.slice(2).split('/')
  if (page === 'import' || page === 'explore' || page === 'product' || page === 'dashboard') {
    try {
      return { page, id: id && decodeURIComponent(id), asin: asin && decodeURIComponent(asin) }
    } catch {
      return { page: 'dashboard' }
    }
  }
  return { page: 'dashboard' }
}

function asError(problem: unknown) {
  return problem instanceof Error ? problem : new Error('操作失败，请重试。')
}

export function App() {
  const [route, setRoute] = useState(readRoute)
  const [saved, setSaved] = useState<DashboardSummary[]>()
  const [report, setReport] = useState<Dashboard>()
  const [listError, setListError] = useState<Error>()
  const [reportError, setReportError] = useState<Error>()
  const [configError, setConfigError] = useState<Error>()
  const [renameError, setRenameError] = useState<Error>()
  const [savingConfig, setSavingConfig] = useState(false)
  const [retry, setRetry] = useState(0)
  const selectedId = route.id || saved?.[0]?.id
  const selected = report?.id === selectedId ? report : undefined

  useEffect(() => {
    function changeRoute() {
      setRoute(readRoute())
      setConfigError(undefined)
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', changeRoute)
    return () => window.removeEventListener('hashchange', changeRoute)
  }, [])

  useEffect(() => {
    let active = true
    setListError(undefined)
    api.list().then(value => { if (active) setSaved(value.dashboards) })
      .catch(error => { if (active) setListError(asError(error)) })
    return () => { active = false }
  }, [retry])

  useEffect(() => {
    setReportError(undefined)
    if (!selectedId || selectedId === report?.id || route.page === 'import') return
    let active = true
    api.dashboard(selectedId).then(value => { if (active) setReport(value) })
      .catch(error => { if (active) setReportError(asError(error)) })
    return () => { active = false }
  }, [selectedId, report?.id, route.page, retry])

  function onSave(value: Dashboard) {
    setReport(value)
    setSaved(current => [value, ...(current ?? [])])
    window.location.hash = url('dashboard', value.id)
  }

  async function rename(name: string) {
    if (!selected) return
    setRenameError(undefined)
    try {
      const updated = await api.rename(selected.id, name)
      setReport(current => current?.id === updated.id ? updated : current)
      setSaved(current => current?.map(item => item.id === updated.id ? { ...item, name: updated.name } : item))
    } catch (error) {
      setRenameError(asError(error))
    }
  }

  async function configure(config: ChartConfig) {
    if (!selected || savingConfig) return
    if (config.explore_metric === selected.config.explore_metric && config.explore_chart === selected.config.explore_chart) return
    setSavingConfig(true)
    setConfigError(undefined)
    try {
      const updated = await api.configure(selected.id, config)
      setReport(current => current?.id === updated.id ? updated : current)
    } catch (error) {
      setConfigError(asError(error))
    } finally {
      setSavingConfig(false)
    }
  }

  const onProduct = (asin: string) => { window.location.hash = url('product', selectedId, asin) }
  const dashboardLink = <a className="button" href={url('dashboard', selectedId)}>返回看板</a>
  const importLink = <a className="button" href={url('import')}>导入 CSV</a>
  const page = route.page
  const product = selected?.analysis.products.find(item => item.asin === route.asin)
  const serviceError = selectedId ? reportError : listError

  return <div className="shell">
    <aside className="sidebar">
      <a className="brand" href={url('dashboard', selectedId)}>
        <span className="brand-icon" aria-hidden="true"><i /><i /><i /></span>
        <span><strong>览数</strong><small>CSV 数据分析工作台</small></span>
      </a>
      <nav aria-label="主导航">
        {nav.map(item => {
          const active = page === item.page || (page === 'product' && item.page === 'dashboard')
          return <a key={item.page} className={active ? 'active' : ''} aria-current={active ? 'page' : undefined}
            href={url(item.page, item.page === 'import' ? undefined : selectedId)}>
            <span className={'nav-icon ' + item.page} aria-hidden="true" />{item.label}
          </a>
        })}
      </nav>
      <div className="sidebar-foot"><small>当前模板</small><strong>亚马逊商品周报</strong></div>
    </aside>

    <div className="workspace">
      <div className="topbar">
        <div className="breadcrumb">
          {page === 'product' && <><a href={url('dashboard', selectedId)}>分析看板</a><span aria-hidden="true">/</span></>}
          <span>{pageLabels[page]}</span>
        </div>
        {page !== 'import' && selected?.is_demo && <span className="chip demo">示例数据</span>}
      </div>
      <main className="content">
        {page === 'import' ? <ImportFlow onSave={onSave} /> : serviceError ? <>
          <ErrorNotice error={serviceError} />
          <div className="title-actions">
            <button className="button" onClick={() => setRetry(value => value + 1)}>重试</button>
            <a className="button" href={url('dashboard')}>打开最近看板</a>
          </div>
        </> : selected ? (
          page === 'explore' ? <Explore report={selected} onProduct={onProduct}
            onConfig={config => void configure(config)} busy={savingConfig}
            notice={configError && <ErrorNotice error={configError} />} />
          : page === 'product' ? (product ? <ProductDetail report={selected} product={product} backLink={dashboardLink} />
            : <section className="card"><h1>找不到该商品</h1>{dashboardLink}</section>)
          : <Overview report={selected} onProduct={onProduct} importLink={importLink}
            onRename={name => void rename(name)}
            notice={renameError && <ErrorNotice error={renameError} />}
            savedSelector={saved && saved.length > 1 && <select aria-label="切换已保存的看板"
              value={selected.id} onChange={event => { window.location.hash = url('dashboard', event.target.value) }}>
              {saved.map(item => <option value={item.id} key={item.id}>
                {item.is_demo ? '示例数据 · ' : ''}{item.name}
              </option>)}
            </select>} />
        ) : selectedId || saved === undefined ? <section className="card" role="status">正在读取看板…</section>
          : <>
            <header className="page-title"><div><h1>{page === 'explore' ? '数据探索' : '亚马逊商品周报'}</h1>
              <p>对比两期销售、流量和转化表现。</p></div></header>
            <section className="card empty-state">
              <h2>还没有保存的看板</h2><p>导入两期销售及流量报表，或使用示例数据预览分析。</p>
              <a className="button primary" href={url('import')}>导入 CSV</a>
            </section>
          </>}
      </main>
    </div>
  </div>
}
