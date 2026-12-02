import { useId } from 'react'
import type { ReactNode } from 'react'
import type { ChartConfig, Comparison, Dashboard, DashboardConfig, Product } from './api'
import { ChangeChart, CompareChart, CompositionChart } from './Charts'
import { changeTone, metrics, metricText, periodText, presenceText, productName, ratioText, relativeText, signedText } from './format'

type ReportProps = { report: Dashboard; onProduct: (asin: string) => void }

export function ReportPills({ report }: { report: Dashboard }) {
  return <div className="report-pills">
    <span className="chip positive">{report.site === 'US' ? '美国站' : report.site} · {report.currency}</span>
    <span className="chip"><b>本期</b>{periodText(report.periods.current)}</span>
    <span className="chip"><b>对照期</b>{periodText(report.periods.previous)}</span>
  </div>
}

function MetricCards({ comparison, config }: { comparison: Comparison; config: DashboardConfig }) {
  return <div className="metric-grid">
    {metrics.map(({ key, label, definition }) => {
      const change = comparison.changes[key]
      return <section className="card metric-card" key={key} title={config.metric_definitions[definition]}>
        <h2>{key === 'sales_cents' ? '本期销售额' : label}</h2>
        <p className="metric-value">{metricText(key, comparison.current[key])}</p>
        <div className="metric-comparison">
          <span className={'delta ' + changeTone(change)}>{key === 'conversion' ? signedText(key, change.absolute) : relativeText(change)}</span>
          <span>对照期 {metricText(key, comparison.previous[key])}</span>
        </div>
      </section>
    })}
  </div>
}

function ProductTable({ products, onProduct }: { products: Product[]; onProduct: ReportProps['onProduct'] }) {
  return <div className="table-wrap">
    <table>
      <thead><tr>
        <th scope="col">商品</th><th scope="col">周期覆盖</th>
        <th scope="col" className="number">对照期销售额</th><th scope="col" className="number">本期销售额</th>
        <th scope="col" className="number">销售额变化</th><th scope="col" className="number">本期订购件数</th>
        <th scope="col" className="number">本期访问会话</th><th scope="col" className="number">本期单位会话销量比</th>
      </tr></thead>
      <tbody>{products.map(product => <tr key={product.asin}>
        <th scope="row">
          <button className="text-link product-link" onClick={() => onProduct(product.asin)}>{productName(product)}</button>
          <small>{product.asin}</small>
        </th>
        <td><span className={'chip ' + (product.presence === 'both' ? '' : 'subtle-warn')}>{presenceText[product.presence]}</span></td>
        <td className="number">{metricText('sales_cents', product.previous.sales_cents)}</td>
        <td className="number">{metricText('sales_cents', product.current.sales_cents)}</td>
        <td className={'number ' + changeTone(product.changes.sales_cents)}>{signedText('sales_cents', product.changes.sales_cents.absolute)}
          <small>{relativeText(product.changes.sales_cents)}</small></td>
        <td className="number">{metricText('units', product.current.units)}</td>
        <td className="number">{metricText('sessions', product.current.sessions)}</td>
        <td className="number">{metricText('conversion', product.current.conversion)}</td>
      </tr>)}</tbody>
    </table>
  </div>
}

function ExploreTable({ products, metric, onProduct }: {
  products: Product[]
  metric: ChartConfig['explore_metric']
  onProduct: ReportProps['onProduct']
}) {
  const key = metric === 'sales' ? 'sales_cents' : 'units'
  const ordered = [...products].sort((a, b) => b.current[key] - a.current[key])
  return <div className="table-wrap">
    <table>
      <thead><tr><th scope="col">商品</th><th scope="col">周期覆盖</th><th scope="col" className="number">对照期</th>
        <th scope="col" className="number">本期</th><th scope="col" className="number">变化量</th>
        <th scope="col" className="number">变化率</th></tr></thead>
      <tbody>{ordered.map(product => <tr key={product.asin}>
        <th scope="row"><button className="text-link product-link" onClick={() => onProduct(product.asin)}>{productName(product)}</button>
          <small>{product.asin}</small></th>
        <td>{presenceText[product.presence]}</td>
        <td className="number">{metricText(key, product.previous[key])}</td>
        <td className="number">{metricText(key, product.current[key])}</td>
        <td className={'number ' + changeTone(product.changes[key])}>{signedText(key, product.changes[key].absolute)}</td>
        <td className="number">{relativeText(product.changes[key])}</td>
      </tr>)}</tbody>
    </table>
  </div>
}

function Findings({ declines, onProduct }: { declines: Product[]; onProduct: ReportProps['onProduct'] }) {
  const largest = declines.slice(0, 2)
  const lead = largest[0]
  const loss = (p: Product) => Math.abs(p.changes.sales_cents.absolute ?? 0)
  const totalLoss = declines.reduce((sum, product) => sum + loss(product), 0)
  const largestLoss = largest.reduce((sum, product) => sum + loss(product), 0)

  return <div className="findings-grid">
    <section className="card">
      <p className="section-kicker">下滑归纳</p>
      <h2>{lead && totalLoss > 0
        ? '前 ' + largest.length + ' 件商品贡献了 ' + ratioText(largestLoss / totalLoss) + ' 的下滑'
        : '本期没有销售额下滑的商品'}</h2>
      {lead && <><p>销售额下降商品合计减少 {metricText('sales_cents', totalLoss)}。</p>
        <ul className="loss-list">{largest.map(product => <li key={product.asin}>
          <button className="text-link" onClick={() => onProduct(product.asin)}>{productName(product)}</button>
          <b className="down">{signedText('sales_cents', product.changes.sales_cents.absolute)}</b>
        </li>)}</ul></>}
    </section>
    <section className="card">
      <p className="section-kicker">下一步核查</p>
      <h2>{lead ? '先查流量，还是先查转化？' : '查看商品两期指标'}</h2>
      {lead && <>
        <p><b>可观察变化</b>　{lead.observations[0] || productName(lead) + ' 的销售额下降。'}</p>
        {lead.suggestions[0] && <p><b>待核查原因</b>　{lead.suggestions[0]}</p>}
        <button className="text-link" onClick={() => onProduct(lead.asin)}>查看商品 →</button>
      </>}
    </section>
  </div>
}

export function Overview({ report, onProduct, importLink, savedSelector, onRename, notice }: ReportProps & {
  importLink: ReactNode
  savedSelector: ReactNode
  onRename: (name: string) => void
  notice?: ReactNode
}) {
  const nameId = useId()
  return <>
    <header className="page-title">
      <div><h1>{report.name}</h1><p>对比两期销售、流量和转化表现。</p></div>
      <div className="title-actions">{savedSelector}{importLink}</div>
    </header>
    <section className="card name-card">
      <label htmlFor={nameId}>看板名称</label>
      <input id={nameId} type="text" maxLength={80} defaultValue={report.name} key={report.name}
        onBlur={event => {
          const value = event.target.value.trim()
          if (value && value !== report.name) onRename(value)
          else event.target.value = report.name
        }}
        onKeyDown={event => { if (event.key === 'Enter') event.currentTarget.blur() }} />
      <small>修改后点击其他位置或按回车保存。</small>
    </section>
    {notice}
    <ReportPills report={report} />
    <MetricCards comparison={report.analysis.totals} config={report.config} />
    <div className="overview-grid">
      <section className="card chart-card">
        <h2>销售额变化</h2><p>按子 ASIN 查看两期销售额差额，最多显示变化最大的 8 件商品。</p>
        <ChangeChart products={report.analysis.products} onProduct={onProduct} />
      </section>
      <section className="card chart-card">
        <h2>本期销售额构成</h2><p>按商品查看本期销售额占比。</p>
        <CompositionChart products={report.analysis.products} metric="sales" onProduct={onProduct} />
      </section>
    </div>
    <Findings declines={report.analysis.declines} onProduct={onProduct} />
    <section className="card">
      <h2>商品明细</h2><p>按子 ASIN 对齐，共 {report.analysis.products.length} 件商品。选择商品查看两期完整指标。</p>
      <ProductTable products={report.analysis.products} onProduct={onProduct} />
    </section>
  </>
}

export function ProductDetail({ report, product, backLink }: { report: Dashboard; product: Product; backLink: ReactNode }) {
  return <>
    <header className="page-title">
      <div><h1>{productName(product)}</h1><p>子 ASIN {product.asin}
        {product.parent_asin && <> · 父 ASIN {product.parent_asin}</>}
        {' · ' + presenceText[product.presence]}</p></div>
      {backLink}
    </header>
    <ReportPills report={report} />
    <MetricCards comparison={product} config={report.config} />
    <div className="overview-grid">
      <section className="card">
        <h2>两期指标对比</h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th scope="col">指标</th><th scope="col" className="number">对照期</th>
              <th scope="col" className="number">本期</th><th scope="col" className="number">变化</th></tr></thead>
            <tbody>{metrics.map(({ key, label }) => <tr key={key}>
              <th scope="row">{label}</th>
              <td className="number">{metricText(key, product.previous[key])}</td>
              <td className="number">{metricText(key, product.current[key])}</td>
              <td className={'number ' + changeTone(product.changes[key])}>{signedText(key, product.changes[key].absolute)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="table-note">单位会话销量比 = 订购件数 ÷ 会话数。会话为 0 时显示 “—”。</p>
      </section>
      <section className="card">
        <h2>下一步核查</h2>
        <h3>可观察变化</h3>
        {product.observations.length ? <ul className="detail-list">
          {product.observations.map((item, index) => <li key={index}>{item}</li>)}
        </ul> : <p>暂无需要标注的指标变化。</p>}
        <h3 className="split-heading">待核查原因</h3>
        {product.suggestions.length ? <ul className="detail-list">
          {product.suggestions.map((item, index) => <li key={index}>{item}</li>)}
        </ul> : <p>本商品未触发排查规则。</p>}
      </section>
    </div>
    <section className="card">
      <h2>数据来源</h2>
      <dl className="checks">
        <div><dt>报表</dt><dd>亚马逊美国站商品销售及流量报表{report.is_demo ? '（模拟）' : ''}</dd></div>
        <div><dt>对照期</dt><dd>{report.periods.previous.filename}</dd></div>
        <div><dt>本期</dt><dd>{report.periods.current.filename}</dd></div>
      </dl>
    </section>
  </>
}

export function Explore({ report, onProduct, onConfig, busy, notice }: ReportProps & {
  onConfig: (config: ChartConfig) => void
  busy: boolean
  notice?: ReactNode
}) {
  const metric = report.config.explore_metric
  const chart = report.config.explore_chart
  const label = metric === 'sales' ? '销售额' : '订购件数'
  return <>
    <header className="page-title"><div><h1>数据探索</h1>
      <p>按商品分组，切换指标和图表查看同一份报表。</p></div></header>
    <ReportPills report={report} />
    {notice}
    <div className="explore-grid">
      <section className="card chart-card">
        <div className="panel-heading">
          <h2>{chart === 'bar' ? '两期' + label + '对比' : '本期' + label + '构成'}</h2>
          <div className="segmented" aria-label="图表类型">
            <button disabled={busy} aria-pressed={chart === 'bar'}
              onClick={() => onConfig({ explore_metric: metric, explore_chart: 'bar' })}>条形图</button>
            <button disabled={busy} aria-pressed={chart === 'pie'}
              onClick={() => onConfig({ explore_metric: metric, explore_chart: 'pie' })}>饼图</button>
          </div>
        </div>
        {chart === 'bar'
          ? <CompareChart products={report.analysis.products} metric={metric} onProduct={onProduct} />
          : <CompositionChart products={report.analysis.products} metric={metric} onProduct={onProduct} />}
      </section>
      <section className="card">
        <h2>图表配置</h2>
        <h3>指标</h3>
        <div className="segmented metric-selector" aria-label="探索指标">
          <button disabled={busy} aria-pressed={metric === 'sales'}
            onClick={() => onConfig({ explore_metric: 'sales', explore_chart: chart })}>销售额</button>
          <button disabled={busy} aria-pressed={metric === 'units'}
            onClick={() => onConfig({ explore_metric: 'units', explore_chart: chart })}>订购件数</button>
        </div>
        <dl className="explore-facts">
          <div><dt>分组字段</dt><dd>商品 / 子 ASIN</dd></div>
          <div><dt>汇总方式</dt><dd>求和</dd></div>
          <div><dt>周期</dt><dd>{chart === 'bar' ? '本期与对照期' : '本期'}</dd></div>
        </dl>
      </section>
    </div>
    <section className="card"><h2>商品数据</h2><p>按商品分组 · {label} · 共 {report.analysis.products.length} 件商品</p>
      <ExploreTable products={report.analysis.products} metric={metric} onProduct={onProduct} />
    </section>
  </>
}
