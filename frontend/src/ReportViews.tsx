import { useId, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import type { ChartConfig, Comparison, Dashboard, DashboardConfig, Joined, MetricSpec, Product } from './api'
import { ChangeChart, CompareChart, CompositionChart, DualAxisChart, TrendChart } from './Charts'
import { changeTone, metricText, periodText, presenceText, productName, ratioText, relativeText, signedText, specOf } from './format'

type ReportProps = { report: Dashboard; onProduct: (entity: string) => void }

export function ReportPills({ report }: { report: Dashboard }) {
  return <>
    <div className="report-pills">
      <span className="chip positive">{report.site === 'US' ? '美国站' : report.site} · {report.currency}</span>
      <span className="chip"><b>本期</b>{periodText(report.periods.current)}</span>
      <span className="chip"><b>对照期</b>{periodText(report.periods.previous)}</span>
    </div>
    {report.aggregation === 'last' && <section className="notice" aria-label="库存汇总口径">
      各期合计使用每个{report.entity.label}在该期内最近一次有记录的快照。
      {report.warnings.length > 0 && <ul>{report.warnings.map(warning => <li key={warning}>{warning}</li>)}</ul>}
    </section>}
  </>
}

function MetricCards({ comparison, config, specs }: {
  comparison: Comparison
  config: DashboardConfig
  specs: MetricSpec[]
}) {
  return <div className="metric-grid">
    {specs.map(spec => {
      const change = comparison.changes[spec.key]
      return <section className="card metric-card" key={spec.key} title={config.metric_definitions[spec.key]}>
        <h2>{spec.ratio ? spec.label : '本期' + spec.label}</h2>
        <p className="metric-value">{metricText(spec, comparison.current[spec.key])}</p>
        <div className="metric-comparison">
          <span className={'delta ' + changeTone(change)}>{spec.ratio ? signedText(spec, change.absolute) : relativeText(change)}</span>
          <span>对照期 {metricText(spec, comparison.previous[spec.key])}</span>
        </div>
      </section>
    })}
  </div>
}

function ProductTable({ products, onProduct, specs, entityLabel }: {
  products: Product[]
  onProduct: ReportProps['onProduct']
  specs: MetricSpec[]
  entityLabel: string
}) {
  const primary = specs[0]
  const secondary = specs.slice(1)
  return <div className="table-wrap">
    <table>
      <thead><tr>
        <th scope="col">{entityLabel}</th><th scope="col">周期覆盖</th>
        <th scope="col" className="number">对照期{primary?.label}</th>
        <th scope="col" className="number">本期{primary?.label}</th>
        <th scope="col" className="number">{primary?.label}变化</th>
        {secondary.map(spec => <th scope="col" className="number" key={spec.key}>本期{spec.label}</th>)}
      </tr></thead>
      <tbody>{products.map(product => <tr key={product.entity}>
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
      </tr>)}</tbody>
    </table>
  </div>
}

function ExploreTable({ products, metric, onProduct, spec, entityLabel }: {
  products: Product[]
  metric: string
  onProduct: ReportProps['onProduct']
  spec: MetricSpec | undefined
  entityLabel: string
}) {
  const key = metric
  const ordered = [...products].sort((a, b) => (b.current[key] ?? 0) - (a.current[key] ?? 0))
  return <div className="table-wrap">
    <table>
      <thead><tr><th scope="col">{entityLabel}</th><th scope="col">周期覆盖</th><th scope="col" className="number">对照期</th>
        <th scope="col" className="number">本期</th><th scope="col" className="number">变化量</th>
        <th scope="col" className="number">变化率</th></tr></thead>
      <tbody>{ordered.map(product => <tr key={product.entity}>
        <th scope="row"><button className="text-link product-link" onClick={() => onProduct(product.entity)}>{productName(product)}</button>
          <small>{product.entity}</small></th>
        <td>{presenceText[product.presence]}</td>
        <td className="number">{metricText(spec, product.previous[key])}</td>
        <td className="number">{metricText(spec, product.current[key])}</td>
        <td className={'number ' + changeTone(product.changes[key])}>{signedText(spec, product.changes[key].absolute)}</td>
        <td className="number">{relativeText(product.changes[key])}</td>
      </tr>)}</tbody>
    </table>
  </div>
}

function Findings({ declines, onProduct, spec, entityLabel }: {
  declines: Product[]
  onProduct: ReportProps['onProduct']
  entityLabel: string
  spec: MetricSpec | undefined
}) {
  const largest = declines.slice(0, 2)
  const lead = largest[0]
  const loss = (p: Product) => spec ? Math.abs(p.changes[spec.key].absolute ?? 0) : 0
  const totalLoss = declines.reduce((sum, product) => sum + loss(product), 0)
  const largestLoss = largest.reduce((sum, product) => sum + loss(product), 0)

  return <div className="findings-grid">
    <section className="card">
      <p className="section-kicker">下滑归纳</p>
      <h2>{lead && totalLoss > 0
        ? '前 ' + largest.length + ' 个' + entityLabel + '贡献了 ' + ratioText(largestLoss / totalLoss) + ' 的下滑'
        : '本期没有' + (spec?.label ?? '指标') + '下滑的' + entityLabel}</h2>
      {lead && <><p>{spec?.label}下降的{entityLabel}合计减少 {metricText(spec, totalLoss)}。</p>
        <ul className="loss-list">{largest.map(product => <li key={product.entity}>
          <button className="text-link" onClick={() => onProduct(product.entity)}>{productName(product)}</button>
          <b className="down">{signedText(spec, product.changes[spec!.key].absolute)}</b>
        </li>)}</ul></>}
    </section>
    <section className="card">
      <p className="section-kicker">下一步核查</p>
      <h2>{lead ? '先查流量，还是先查转化？' : '查看' + entityLabel + '两期指标'}</h2>
      {lead && <>
        <p><b>可观察变化</b>　{lead.observations[0] || productName(lead) + ' 的销售额下降。'}</p>
        {lead.suggestions[0] && <p><b>待核查原因</b>　{lead.suggestions[0]}</p>}
        <button className="text-link" onClick={() => onProduct(lead.entity)}>查看{entityLabel} →</button>
      </>}
    </section>
  </div>
}

export function Overview({ report, onProduct, importLink, savedSelector, onRename, notice, linksPanel }: ReportProps & {
  importLink: ReactNode
  savedSelector: ReactNode
  onRename: (name: string) => void
  notice?: ReactNode
  linksPanel?: ReactNode
}) {
  const nameId = useId()
  const primary = report.metrics[0]
  const entityLabel = report.entity.label
  const trendMetric = report.analysis.primary_metric
  return <>
    <header className="page-title">
      <div><h1>{report.name}</h1><p>对比两期{primary?.label ?? '指标'}及其构成。</p></div>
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
    <MetricCards comparison={report.analysis.totals} config={report.config} specs={report.metrics} />
    {report.analysis.timeseries?.available && <section className="card chart-card">
      <div className="panel-heading">
        <h2>{primary?.label}每日趋势</h2>
        <span className="chip">{report.periods.current.grain === 'daily' ? '每日明细' : '按日汇总'}</span>
      </div>
      <p>本期有 {report.analysis.timeseries.days.length} 天的{primary?.label}明细，两期从各自的开始日期按天对齐。</p>
      <TrendChart current={{
          start: report.periods.current.start,
          days: report.analysis.timeseries.days,
          values: report.analysis.timeseries.series[trendMetric] ?? [],
        }}
        previous={report.analysis.timeseries.previous?.series[trendMetric]?.length
          ? {
            start: report.periods.previous.start,
            days: report.analysis.timeseries.previous.days,
            values: report.analysis.timeseries.previous.series[trendMetric] ?? [],
          }
          : undefined}
        spec={specOf(report.metrics, trendMetric)} />
    </section>}
    <div className="overview-grid">
      <section className="card chart-card">
        <h2>{primary?.label}变化</h2><p>按{entityLabel}查看两期{primary?.label}差额，最多显示变化最大的 8 个{entityLabel}。</p>
        <ChangeChart products={report.analysis.products} metric={primary?.key ?? 'sales_cents'}
          spec={primary} entityLabel={entityLabel} onProduct={onProduct} />
      </section>
      <section className="card chart-card">
        <h2>本期{primary?.label}构成</h2><p>按{entityLabel}查看本期{primary?.label}占比。</p>
        <CompositionChart products={report.analysis.products} metric={primary?.key ?? 'sales_cents'}
          spec={primary} onProduct={onProduct} />
      </section>
    </div>
    <Findings declines={report.analysis.declines} onProduct={onProduct}
      spec={specOf(report.metrics, trendMetric)} entityLabel={entityLabel} />
    {linksPanel}
    <section className="card">
      <h2>{entityLabel} 明细</h2><p>按{entityLabel}对齐，共 {report.analysis.products.length} 个{entityLabel}。选择后查看两期完整指标。</p>
      <ProductTable products={report.analysis.products} onProduct={onProduct}
        specs={report.metrics} entityLabel={entityLabel} />
    </section>
  </>
}

export function ProductDetail({ report, product, backLink }: { report: Dashboard; product: Product; backLink: ReactNode }) {
  return <>
    <header className="page-title">
      <div><h1>{productName(product)}</h1><p>{report.entity.label} {product.entity}
        {product.parent_asin && <> · 上级 {product.parent_asin}</>}
        {' · ' + presenceText[product.presence]}</p></div>
      {backLink}
    </header>
    <ReportPills report={report} />
    {product.snapshot_dates && <p className="table-note">
      库存快照 · 对照期 {product.snapshot_dates.previous ?? '无记录'} · 本期 {product.snapshot_dates.current ?? '无记录'}
    </p>}
    <MetricCards comparison={product} config={report.config} specs={report.metrics} />
    <div className="overview-grid">
      <section className="card">
        <h2>两期指标对比</h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th scope="col">指标</th><th scope="col" className="number">对照期</th>
              <th scope="col" className="number">本期</th><th scope="col" className="number">变化</th></tr></thead>
            <tbody>{report.metrics.map(spec => <tr key={spec.key}>
              <th scope="row">{spec.label}</th>
              <td className="number">{metricText(spec, product.previous[spec.key])}</td>
              <td className="number">{metricText(spec, product.current[spec.key])}</td>
              <td className={'number ' + changeTone(product.changes[spec.key])}>{signedText(spec, product.changes[spec.key].absolute)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="table-note">{report.metrics.filter(spec => spec.ratio).map(spec => report.config.metric_definitions[spec.key]).join(' ')}</p>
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
        <div><dt>报表</dt><dd>{report.template_name}{report.is_demo ? '（模拟）' : ''}</dd></div>
        <div><dt>对照期</dt><dd>{report.periods.previous.filename}</dd></div>
        <div><dt>本期</dt><dd>{report.periods.current.filename}</dd></div>
      </dl>
    </section>
  </>
}

export function Linked({ joined, onBack, onUnlink }: {
  joined: Joined
  onBack: ReactNode
  onUnlink?: () => void
}) {
  const { left, right, join } = joined
  const leftSpec = join.left_label
  const rightSpec = join.right_label
  const entityLabel = left.entity.label
  const entityId = useId()
  const [entity, setEntity] = useState(join.entities[0] ?? '')
  const [page, setPage] = useState(0)
  const points = join.pairs[entity] ?? []
  const pageSize = 50
  const pageCount = Math.ceil(points.length / pageSize)
  const chartValues = useMemo(() => {
    const byDay = new Map(points.map(point => [point.day, point]))
    return {
      left: join.days.map(day => byDay.get(day)?.left ?? null),
      right: join.days.map(day => byDay.get(day)?.right ?? null),
    }
  }, [join.days, points])
  return <>
    <header className="page-title">
      <div><h1>{left.name} · {right.name}</h1>
        <p>按{entityLabel}与日期关联两份每日明细，共 {join.matched} 个匹配点。</p></div>
      {onBack}
    </header>
    <div className="report-pills">
      <span className="chip positive">{entityLabel} · {join.entities.length} 个</span>
      <span className="chip">{join.days.length} 天</span>
      <span className="chip">{leftSpec.label} × {rightSpec.label}</span>
    </div>
    {(join.left_only > 0 || join.right_only > 0) && <section className="notice" aria-label="关联提示">
      <strong>关联提示</strong>
      <ul>
        {join.left_only > 0 && <li>有 {join.left_only} 个日期点只有「{left.name}」的数据，缺少「{right.name}」的对应值。</li>}
        {join.right_only > 0 && <li>有 {join.right_only} 个日期点只有「{right.name}」的数据，缺少「{left.name}」的对应值。</li>}
      </ul>
    </section>}
    <section className="card chart-card">
      <h2>{leftSpec.label}与{rightSpec.label}联动</h2>
      <p>左轴为{leftSpec.label}，右轴为{rightSpec.label}，按日对齐。</p>
      {entity && <>
        <div className="title-actions">
          <label htmlFor={entityId}>查看{entityLabel}</label>
          <select id={entityId} value={entity} onChange={event => {
            setEntity(event.target.value)
            setPage(0)
          }}>
            {join.entities.map(item => <option key={item} value={item}>{item}</option>)}
          </select>
        </div>
        <DualAxisChart days={join.days} left={chartValues.left} right={chartValues.right}
          leftSpec={leftSpec} rightSpec={rightSpec}
          label={entity + '的' + leftSpec.label + '与' + rightSpec.label + '联动折线图'} />
      </>}
    </section>
    <section className="card">
      <h2>关联明细</h2>
      <div className="table-wrap">
        <table>
          <thead><tr><th scope="col">{entityLabel}</th><th scope="col">站点</th><th scope="col">日期</th>
            <th scope="col" className="number">{leftSpec.label}</th>
            <th scope="col" className="number">{rightSpec.label}</th></tr></thead>
          <tbody>{points.slice(page * pageSize, (page + 1) * pageSize).map(point => <tr key={point.day}>
            <th scope="row">{entity}</th>
            <td>{point.site || join.left_site || left.site}</td>
            <td>{point.day}</td>
            <td className="number">{metricText(leftSpec, point.left)}</td>
            <td className="number">{metricText(rightSpec, point.right)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      {pageCount > 1 && <div className="title-actions">
        <button className="button" disabled={page === 0} onClick={() => setPage(page - 1)}>上一页</button>
        <span>第 {page + 1} / {pageCount} 页</span>
        <button className="button" disabled={page + 1 >= pageCount} onClick={() => setPage(page + 1)}>下一页</button>
      </div>}
    </section>
    {onUnlink && <div className="title-actions">
      <button className="button" onClick={onUnlink}>解除关联</button>
    </div>}
  </>
}

export function Explore({ report, onProduct, onConfig, busy, notice }: ReportProps & {
  onConfig: (config: ChartConfig) => void
  busy: boolean
  notice?: ReactNode
}) {
  const metric = report.config.explore_metric
  const chart = report.config.explore_chart
  const spec = specOf(report.metrics, metric)
  const label = spec?.label ?? metric
  const choices = report.metrics.filter(item => !item.ratio)
  return <>
    <header className="page-title"><div><h1>数据探索</h1>
      <p>按{report.entity.label}分组，切换指标和图表查看同一份报表。</p></div></header>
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
          ? <CompareChart products={report.analysis.products} metric={metric}
              spec={spec} entityLabel={report.entity.label} onProduct={onProduct} />
          : <CompositionChart products={report.analysis.products} metric={metric}
              spec={specOf(report.metrics, metric)} onProduct={onProduct} />}
      </section>
      <section className="card">
        <h2>图表配置</h2>
        <h3>指标</h3>
        <div className="segmented metric-selector" aria-label="探索指标">
          {choices.map(item => <button key={item.key} disabled={busy} aria-pressed={metric === item.key}
            onClick={() => onConfig({ explore_metric: item.key, explore_chart: chart })}>{item.label}</button>)}
        </div>
        <dl className="explore-facts">
          <div><dt>分组字段</dt><dd>{report.entity.label}</dd></div>
          <div><dt>汇总方式</dt><dd>{report.aggregation === 'last' ? '汇总各实体最近快照' : '求和'}</dd></div>
          <div><dt>周期</dt><dd>{chart === 'bar' ? '本期与对照期' : '本期'}</dd></div>
        </dl>
      </section>
    </div>
    <section className="card"><h2>{report.entity.label}数据</h2>
      <p>按{report.entity.label}分组 · {label} · 共 {report.analysis.products.length} 个{report.entity.label}</p>
      <ExploreTable products={report.analysis.products} metric={metric} onProduct={onProduct}
        spec={spec} entityLabel={report.entity.label} />
    </section>
  </>
}
