import { useEffect, useState } from 'react'
import type { ChartConfig, Dashboard, DashboardSummary, Joined, LinkSummary, Product } from './api'
import { api } from './api'
import { BatchLibrary } from './BatchLibrary'
import { ErrorNotice, ImportFlow } from './ImportFlow'
import { Explore, Linked, Overview, ProductDetail } from './ReportViews'

type Page = 'dashboard' | 'import' | 'explore' | 'product' | 'linked' | 'library'
const nav = [
  { page: 'dashboard', label: '分析看板' },
  { page: 'import', label: '导入 CSV' },
  { page: 'library', label: '报表库' },
  { page: 'explore', label: '数据探索' },
] as const
const pageLabels = {
  dashboard: '分析看板', import: '导入 CSV', explore: '数据探索',
  product: '商品详情', linked: '报表关联', library: '报表库',
}

function url(page: Page, id?: string, entity?: string) {
  return '#/' + [page, id, entity].filter(Boolean).map(value => encodeURIComponent(value!)).join('/')
}

function readRoute(): { page: Page; id?: string; entity?: string } {
  const [page, id, entity] = window.location.hash.slice(2).split('/')
  if (page === 'import' || page === 'explore' || page === 'product' || page === 'dashboard'
    || page === 'linked' || page === 'library') {
    try {
      return { page, id: id && decodeURIComponent(id), entity: entity && decodeURIComponent(entity) }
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
  const [loadedLinks, setLoadedLinks] = useState<{ dashboardId: string; items: LinkSummary[] }>()
  const [linksRevision, setLinksRevision] = useState(0)
  const [linkedResult, setLinkedResult] = useState<{ leftId: string; rightId: string; result: Joined | Error }>()
  const [linkedRetry, setLinkedRetry] = useState(0)
  const [linkError, setLinkError] = useState<Error>()
  const [savingConfig, setSavingConfig] = useState(false)
  const [productResult, setProductResult] = useState<{ dashboardId: string; entity: string; product: Product }>()
  const [productError, setProductError] = useState<Error>()
  const [retry, setRetry] = useState(0)
  const selectedId = (route.page === 'library' ? undefined : route.id) || saved?.[0]?.id
  const selected = report?.id === selectedId ? report : undefined
  const links = loadedLinks?.dashboardId === selectedId ? loadedLinks?.items : undefined
  const onImportPage = route.page === 'import' || route.page === 'library'
  const linkedWith = route.page === 'linked' ? route.entity : undefined
  const currentLink = links?.find(item => item.dashboard_id === linkedWith)
  const pairResult = linkedResult?.leftId === selectedId && linkedResult?.rightId === linkedWith
    ? linkedResult?.result : undefined

  useEffect(() => {
    function changeRoute() {
      setRoute(readRoute())
      setConfigError(undefined)
      setLinkError(undefined)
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
    if (!selectedId || selectedId === report?.id || onImportPage) return
    let active = true
    api.dashboard(selectedId).then(value => { if (active) setReport(value) })
      .catch(error => { if (active) setReportError(asError(error)) })
    return () => { active = false }
  }, [selectedId, report?.id, onImportPage, retry])

  useEffect(() => {
    if (!selectedId || onImportPage) return
    let active = true
    api.links(selectedId).then(value => {
      if (active) setLoadedLinks({ dashboardId: selectedId, items: value.links })
    }).catch(() => {
      if (active) setLoadedLinks({ dashboardId: selectedId, items: [] })
    })
    return () => { active = false }
  }, [selectedId, onImportPage, linkedWith, linksRevision])

  useEffect(() => {
    const entity = route.page === 'product' ? route.entity : undefined
    if (!selectedId || !entity) { setProductResult(undefined); return }
    let active = true
    setProductError(undefined)
    api.entity(selectedId, entity).then(product => {
      if (active) setProductResult({ dashboardId: selectedId, entity, product })
    }).catch(problem => {
      if (active) setProductError(asError(problem))
    })
    return () => { active = false }
  }, [selectedId, route.page, route.entity, retry])

  useEffect(() => {
    if (!selectedId || !linkedWith) { setLinkedResult(undefined); return }
    let active = true
    const record = (result: Joined | Error) => {
      if (active) setLinkedResult({ leftId: selectedId, rightId: linkedWith, result })
    }
    api.joined(selectedId, linkedWith).then(record).catch(error => record(asError(error)))
    return () => { active = false }
  }, [selectedId, linkedWith, linkedRetry])

  function onSave(value: Dashboard) {
    setReport(value)
    setSaved(current => [value, ...(current ?? [])])
    window.location.hash = url('dashboard', value.id)
  }

  function openJoined(otherId: string) {
    if (selectedId) window.location.hash = url('linked', selectedId, otherId)
  }

  async function link(otherId: string) {
    if (!selectedId) return
    const origin = window.location.hash
    setLinkError(undefined)
    try {
      await api.link(selectedId, otherId)
      setLinksRevision(value => value + 1)
      if (window.location.hash === origin) openJoined(otherId)
    } catch (error) {
      if (window.location.hash === origin) setLinkError(asError(error))
    }
  }

  async function unlink(linkId: string) {
    const origin = window.location.hash
    setLinkError(undefined)
    try {
      await api.unlink(linkId)
      setLoadedLinks(current => current && {
        ...current, items: current.items.filter(item => item.id !== linkId),
      })
      setLinksRevision(value => value + 1)
      if (route.page === 'linked' && window.location.hash === origin) {
        window.location.hash = url('dashboard', selectedId)
      }
    } catch (error) {
      if (window.location.hash === origin) setLinkError(asError(error))
    }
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

  const onProduct = (entity: string) => { window.location.hash = url('product', selectedId, entity) }
  const dashboardLink = <a className="button" href={url('dashboard', selectedId)}>返回看板</a>
  const importLink = <a className="button" href={url('import')}>导入 CSV</a>
  const page = route.page
  const product = productResult && productResult.entity === route.entity
    && productResult.dashboardId === selectedId ? productResult.product : undefined
  const serviceError = selectedId ? reportError : listError
  const compatibleBoards = saved?.filter(item => selected?.linkable && item.linkable
    && item.id !== selected.id && item.site === selected.site
    && item.currency === selected.currency
    && (!item.entity_key || item.entity_key === selected.entity.key)) ?? []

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
            href={url(item.page, item.page === 'import' || item.page === 'library' ? undefined : selectedId)}>
            <span className={'nav-icon ' + item.page} aria-hidden="true" />{item.label}
          </a>
        })}
      </nav>
      <div className="sidebar-foot"><small>当前模板</small><strong>{selected?.template_name ?? '两期对比'}</strong></div>
    </aside>

    <div className="workspace">
      <div className="topbar">
        <div className="breadcrumb">
          {page === 'product' && <>
            <a href={url('dashboard', selectedId)}>分析看板</a><span aria-hidden="true">/</span>
          </>}
          {/* The template's source category keeps multi-source navigation legible. */}
          {(page === 'dashboard' || page === 'explore' || page === 'product') && selected?.category
            && <><span>{selected.category}</span><span aria-hidden="true">/</span></>}
          <span>{pageLabels[page]}</span>
        </div>
        {page !== 'import' && selected?.is_demo && <span className="chip demo">示例数据</span>}
      </div>
      <main className="content">
        {page === 'import' ? <ImportFlow onSave={onSave} />
          : page === 'library' ? <BatchLibrary key={route.id} initialCurrentId={route.id} onOpen={onSave} />
          : serviceError ? <>
          <ErrorNotice error={serviceError} />
          <div className="title-actions">
            <button className="button" onClick={() => setRetry(value => value + 1)}>重试</button>
            <a className="button" href={url('dashboard')}>打开最近看板</a>
          </div>
        </> : selected ? (
          page === 'linked' ? <>
            {linkError && <ErrorNotice error={linkError} />}
            {pairResult instanceof Error || !linkedWith ? <>
              <ErrorNotice error={pairResult instanceof Error ? pairResult : new Error('请选择要关联的看板。')} />
              <div className="title-actions">
                {linkedWith && <button className="button" onClick={() => {
                  setLinkedResult(undefined)
                  setLinkedRetry(value => value + 1)
                }}>重试</button>}
                {dashboardLink}
              </div>
            </> : pairResult
              ? <Linked key={selected.id + '/' + linkedWith} joined={pairResult} onBack={dashboardLink}
                onUnlink={currentLink ? () => void unlink(currentLink.id) : undefined} />
              : <section className="card" role="status">正在关联看板…</section>}
          </>
          : page === 'explore' ? <Explore report={selected} onProduct={onProduct}
            onConfig={config => void configure(config)} busy={savingConfig}
            notice={configError && <ErrorNotice error={configError} />} />
          : page === 'product' ? (product ? <ProductDetail report={selected} product={product} backLink={dashboardLink} />
            : productError ? <><ErrorNotice error={productError} /><div className="title-actions">{dashboardLink}</div></>
            : <section className="card" role="status">正在读取商品明细…</section>)
          : <Overview report={selected} onProduct={onProduct} importLink={importLink}
            onRename={name => void rename(name)}
            notice={renameError && <ErrorNotice error={renameError} />}
            linksPanel={(selected.linkable || !!links?.length) && <>
              {linkError && <ErrorNotice error={linkError} />}
              <section className="card">
                <h2>{selected.linkable ? '关联其他看板' : '已关联看板'}</h2>
                {selected.linkable && <p>按{selected.entity.label}与日期把两份每日明细关联，查看不同指标之间的联动趋势。</p>}
                {links && links.length > 0 ? <ul className="loss-list">
                  {links.map(item => <li key={item.id}>
                    {compatibleBoards.some(board => board.id === item.dashboard_id)
                      ? <button className="text-link" onClick={() => openJoined(item.dashboard_id)}>{item.name}</button>
                      : <span>{item.name}</span>}
                    <button className="text-link" aria-label={'解除与「' + item.name + '」的关联'}
                      onClick={() => void unlink(item.id)}>解除关联</button>
                  </li>)}
                </ul> : <p className="table-note">还没有关联的看板。</p>}
                <div className="title-actions">
                  {compatibleBoards.filter(item => !links?.some(link => link.dashboard_id === item.id))
                    .map(item => <button key={item.id} className="button"
                      onClick={() => void link(item.id)}>关联「{item.name}」</button>)}
                </div>
              </section>
            </>}
            savedSelector={saved && saved.length > 1 && <select aria-label="切换已保存的看板"
              value={selected.id} onChange={event => { window.location.hash = url('dashboard', event.target.value) }}>
              {saved.map(item => <option value={item.id} key={item.id}>
                {item.is_demo ? '示例数据 · ' : ''}{item.name}
              </option>)}
            </select>} />
        ) : selectedId || saved === undefined ? <section className="card" role="status">正在读取看板…</section>
          : <>
            <header className="page-title"><div><h1>{page === 'explore' ? '数据探索' : '分析看板'}</h1>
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
