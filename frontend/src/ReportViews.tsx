import { useEffect, useId, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import type { AnalysisSummary, ChartConfig, Comparison, Dashboard, DashboardConfig, Joined, MetricSpec, Product } from './api'
import { api } from './api'
import { ChangeChart, CompareChart, CompositionChart, DualAxisChart, TrendChart } from './Charts'
import { EntityTable } from './EntityTable'
import { ErrorNotice } from './ImportFlow'
import { changeTone, inlineLabel, metricText, periodText, presenceText, productName, ratioText, relativeText, signedText, specOf } from './format'

type ReportProps = { report: Dashboard; onProduct: (entity: string) => void }

/** Load the chart rows for one metric without pulling the whole entity list. */
function useMetricSummary(dashboardId: string, metric: string, rulesVersion: string) {
  const [attempt, setAttempt] = useState(0)
  const key = JSON.stringify([dashboardId, metric, rulesVersion, attempt])
  const [result, setResult] = useState<{ key: string; summary?: AnalysisSummary; error?: Error }>()
  useEffect(() => {
    let active = true
    api.summary(dashboardId, metric).then(summary => {
      if (active) setResult({ key, summary })
    }).catch(problem => {
      if (active) setResult({ key, error: problem instanceof Error ? problem : new Error('无法读取图表数据。') })
    })
    return () => { active = false }
  }, [key, dashboardId, metric])
  return { result: result?.key === key ? result : undefined, retry: () => setAttempt(value => value + 1) }
}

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

function Findings({ declines, declineCount, declineLoss, onProduct, spec, entityLabel }: {
  declines: Product[]
  declineCount: number
  declineLoss: number
  onProduct: ReportProps['onProduct']
  entityLabel: string
  spec: MetricSpec | undefined
}) {
  const largest = declines.slice(0, 2)
  const lead = largest[0]
  const loss = (p: Product) => spec ? Math.abs(p.changes[spec.key].absolute ?? 0) : 0
  // The counts and the total come from the whole report, not from the two
  // rows shown here, so the summary still describes every declining entity.
  const totalLoss = declineLoss
  const largestLoss = largest.reduce((sum, product) => sum + loss(product), 0)

  return <div className="findings-grid">
    <section className="card">
      <p className="section-kicker">下滑归纳</p>
      <h2>{lead && totalLoss > 0
        ? '前 ' + largest.length + ' 个' + inlineLabel(entityLabel) + '贡献了 ' + ratioText(largestLoss / totalLoss) + ' 的下滑'
        : '本期没有' + (spec?.label ?? '指标') + '下滑的' + entityLabel}</h2>
      {lead && <><p>{spec?.label}下降的 {declineCount} 个{entityLabel}合计减少 {metricText(spec, totalLoss)}。</p>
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
  // Reload the detail list when the dashboard identity or config changes.
  const reportVersion = report.created_at + report.name + report.config.explore_metric
  const nameId = useId()
  const metric = report.analysis.primary_metric
  const primary = specOf(report.metrics, metric)
  const primaryLabel = primary?.label ?? '指标'
  const entityLabel = report.entity.label
  return <>
    <header className="page-title">
      <div><h1>{report.name}</h1><p>对比两期{primaryLabel}及其构成。</p></div>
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
        <h2>{primaryLabel}每日趋势</h2>
        <span className="chip">{report.periods.current.grain === 'daily' ? '每日明细' : '按日汇总'}</span>
      </div>
      <p>本期有 {report.analysis.timeseries.days.length} 天的{primaryLabel}明细，两期从各自的开始日期按天对齐。</p>
      <TrendChart current={{
          start: report.periods.current.start,
          days: report.analysis.timeseries.days,
          values: report.analysis.timeseries.series[metric] ?? [],
        }}
        previous={report.analysis.timeseries.previous?.series[metric]?.length
          ? {
            start: report.periods.previous.start,
            days: report.analysis.timeseries.previous.days,
            values: report.analysis.timeseries.previous.series[metric] ?? [],
          }
          : undefined}
        spec={primary} />
    </section>}
    <div className="overview-grid">
      <section className="card chart-card">
        <h2>{primaryLabel}变化</h2><p>按{entityLabel}查看两期{primaryLabel}差额，最多显示变化最大的 8 个{entityLabel}。</p>
        <ChangeChart rows={report.analysis.summary.change_top} metric={metric}
          spec={primary} entityLabel={entityLabel} onProduct={onProduct} />
      </section>
      <section className="card chart-card">
        <h2>本期{primaryLabel}构成</h2><p>按{entityLabel}查看本期{primaryLabel}占比。</p>
        <CompositionChart rows={report.analysis.summary.composition.top}
          other={report.analysis.summary.composition.other}
          total={report.analysis.summary.composition.total}
          metric={metric} spec={primary} onProduct={onProduct} />
      </section>
    </div>
    <Findings declines={report.analysis.summary.declines} declineCount={report.analysis.summary.decline_count}
      declineLoss={report.analysis.summary.decline_loss} onProduct={onProduct}
      spec={primary} entityLabel={entityLabel} />
    {linksPanel}
    <EntityTable dashboardId={report.id} specs={report.metrics} entityLabel={entityLabel}
      metric={metric} onProduct={onProduct} version={reportVersion} />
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
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<Error>()

  async function exportJoin() {
    setExporting(true)
    setExportError(undefined)
    try {
      await api.exportJoined(left.id, right.id)
    } catch (problem) {
      setExportError(problem instanceof Error ? problem : new Error('无法导出文件。'))
    } finally {
      setExporting(false)
    }
  }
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
    <div className="title-actions">
      <button className="button" disabled={exporting} onClick={() => void exportJoin()}>
        {exporting ? '正在导出…' : '导出联动明细 CSV'}
      </button>
      {onUnlink && <button className="button" onClick={onUnlink}>解除关联</button>}
    </div>
    {exportError && <ErrorNotice error={exportError} />}
  </>
}

export function Explore({ report, onProduct, onConfig, busy, notice }: ReportProps & {
  onConfig: (config: ChartConfig) => void
  busy: boolean
  notice?: ReactNode
}) {
  const metric = report.config.explore_metric
  const canCompose = report.config.composition_metrics.includes(metric)
  const chart = canCompose ? report.config.explore_chart : 'bar'
  const spec = specOf(report.metrics, metric)
  const label = spec?.label ?? metric
  const aggregation = canCompose
    ? (report.aggregation === 'last' ? '汇总各实体最近快照' : '求和')
    : '汇总各实体的分子与分母后求均值'
  const choices = report.metrics.filter(item => report.config.explore_metrics.includes(item.key))
  const { result, retry } = useMetricSummary(report.id, metric, report.config.rules_version)
  const summary = result?.summary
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
            <button disabled={busy || !canCompose} aria-pressed={chart === 'pie'}
              onClick={() => onConfig({ explore_metric: metric, explore_chart: 'pie' })}>饼图</button>
          </div>
        </div>
        {result?.error
          ? <><ErrorNotice error={result.error} />
            <div className="title-actions"><button className="button" onClick={retry}>重新读取图表</button></div></>
          : summary === undefined
          ? <p className="chart-empty" role="status">正在读取{label}数据…</p>
          : chart === 'bar'
            ? <CompareChart rows={summary.change_top} metric={metric}
                spec={spec} entityLabel={report.entity.label} onProduct={onProduct} />
            : <CompositionChart rows={summary.composition.top} other={summary.composition.other}
                total={summary.composition.total} metric={metric}
                spec={spec} onProduct={onProduct} />}
      </section>
      <section className="card">
        <h2>图表配置</h2>
        <h3>指标</h3>
        <div className="segmented metric-selector" aria-label="探索指标">
          {choices.map(item => <button key={item.key} disabled={busy} aria-pressed={metric === item.key}
            onClick={() => onConfig({
              explore_metric: item.key,
              explore_chart: report.config.composition_metrics.includes(item.key) ? chart : 'bar',
            })}>{item.label}</button>)}
        </div>
        {!canCompose && <p className="table-note">此指标支持条形图对比。</p>}
        <dl className="explore-facts">
          <div><dt>分组字段</dt><dd>{report.entity.label}</dd></div>
          <div><dt>汇总方式</dt><dd>{aggregation}</dd></div>
          <div><dt>周期</dt><dd>{chart === 'bar' ? '本期与对照期' : '本期'}</dd></div>
        </dl>
      </section>
    </div>
    <EntityTable dashboardId={report.id} specs={report.metrics} entityLabel={report.entity.label}
      metric={metric} onProduct={onProduct} version={report.config.rules_version} />
  </>
}
