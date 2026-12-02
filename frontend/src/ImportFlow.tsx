import { useEffect, useId, useState } from 'react'
import type { DragEvent, FormEvent } from 'react'
import { ApiError, api } from './api'
import type { Batch, Dashboard, DatePeriod, PeriodKey, Preview, TemplateInfo } from './api'
import { groupTemplates } from './api'
import { SaveBatchAction } from './BatchLibrary'
import { metricText, periodText } from './format'

type Entry = DatePeriod & { file: File | null }
const periodLabels = { previous: '对照期', current: '本期' }
const periods: PeriodKey[] = ['previous', 'current']
const emptyEntry: Entry = { start: '', end: '', file: null }
const initialEntries = {
  previous: emptyEntry,
  current: emptyEntry,
}

export function ErrorNotice({ error }: { error: Error }) {
  return <section className="notice error" role="alert">
    <strong>{error.message}</strong>
    {error instanceof ApiError && error.issues.length > 0 && <ul>
      {error.issues.map((issue, index) => {
        const period = issue.period === 'current' || issue.period === 'previous' ? periodLabels[issue.period] : ''
        return <li key={index}>{[period, issue.row ? '第 ' + issue.row + ' 行' : '', issue.field, issue.message]
          .filter(Boolean).join(' · ')}</li>
      })}
    </ul>}
  </section>
}

function FileEntry({ label, entry, onChange, disabled }: {
  label: string
  entry: Entry
  onChange: (entry: Entry) => void
  disabled: boolean
}) {
  const fileId = useId()
  const [dragging, setDragging] = useState(false)

  function drop(event: DragEvent) {
    event.preventDefault()
    setDragging(false)
    const file = event.dataTransfer.files.item(0)
    if (file && !disabled) onChange({ ...entry, file })
  }

  return <fieldset className="file-panel" disabled={disabled}>
    <legend>{label}</legend>
    <div className="date-inputs">
      <label>{label}开始日期<input type="date" required value={entry.start}
        onChange={event => onChange({ ...entry, start: event.target.value })} /></label>
      <label>{label}结束日期<input type="date" required value={entry.end}
        onChange={event => onChange({ ...entry, end: event.target.value })} /></label>
    </div>
    <label className={'dropzone' + (dragging ? ' dragging' : '')} htmlFor={fileId}
      onDragOver={event => { event.preventDefault(); setDragging(true) }}
      onDragLeave={() => setDragging(false)} onDrop={drop}>
      <input className="sr-only" type="file" id={fileId} accept=".csv,text/csv"
        aria-label={label + ' CSV'} onChange={event => {
          const file = event.target.files?.[0]
          if (file) onChange({ ...entry, file })
        }} />
      <span className="file-symbol" aria-hidden="true">↑</span>
      <strong>{entry.file?.name || '选择 CSV'}</strong>
      <small>{entry.file ? '点击更换文件' : '或将文件拖到此处'}</small>
    </label>
  </fieldset>
}

function FieldConfirmation({ preview, period }: { preview: Preview; period: PeriodKey }) {
  const source = preview.periods[period]
  return <section className="file-panel confirmed">
    <div className="panel-heading"><h3>{periodLabels[period]}</h3><span className="chip positive">字段已识别</span></div>
    <p>{periodText(source)} · {source.row_count} 行</p>
    <p className="file-name">{source.filename}</p>
    <dl className="fields">
      {preview.fields[period].filter(field => field.header || field.required).map(field => <div key={field.key}>
        <dt>{field.label}</dt><dd>{field.header || '未识别'}</dd>
      </div>)}
    </dl>
  </section>
}

export function ImportFlow({ onSave }: { onSave: (report: Dashboard) => void }) {
  const [mode, setMode] = useState<'comparison' | 'single'>('comparison')
  const [templates, setTemplates] = useState<TemplateInfo[]>([])
  const [template, setTemplate] = useState('')
  const [entries, setEntries] = useState<Record<PeriodKey, Entry>>(initialEntries)
  const [singleEntry, setSingleEntry] = useState(emptyEntry)
  const [savedBatch, setSavedBatch] = useState<Batch>()
  const [preview, setPreview] = useState<Preview>()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error>()
  const nameId = useId()
  const templateId = useId()

  useEffect(() => {
    let active = true
    api.templates().then(({ templates: list }) => {
      if (!active) return
      setTemplates(list)
      setTemplate(current => current || list[0]?.key || '')
    }).catch(() => {})
    return () => { active = false }
  }, [])

  const active = templates.find(item => item.key === template)
  const single = mode === 'single'

  function show(value: Preview) {
    setPreview(value)
    setName(value.name + ' · ' + periodText(value.periods.current))
  }

  function reset() {
    setPreview(undefined)
    setName('')
    setError(undefined)
  }

  async function perform(work: () => Promise<void>) {
    setBusy(true)
    setError(undefined)
    try {
      await work()
    } catch (problem) {
      setError(problem instanceof Error ? problem : new Error('操作失败，请重试。'))
    } finally {
      setBusy(false)
    }
  }

  function checkFiles(event: FormEvent) {
    event.preventDefault()
    const body = new FormData()
    for (const period of periods) {
      const entry = entries[period]
      if (!entry.file) {
        setError(new Error('请选择' + periodLabels[period] + ' CSV。'))
        return
      }
      body.append('file_' + period, entry.file)
      body.append(period + '_start', entry.start)
      body.append(period + '_end', entry.end)
    }
    if (template) body.append('template', template)
    void perform(async () => show(await api.preview(body)))
  }

  function importSingle(event: FormEvent) {
    event.preventDefault()
    if (!singleEntry.file) {
      setError(new Error('请选择单期 CSV。'))
      return
    }
    const body = new FormData()
    body.append('file', singleEntry.file)
    body.append('start', singleEntry.start)
    body.append('end', singleEntry.end)
    body.append('template', template)
    void perform(async () => {
      setSavedBatch(await api.importBatch(body))
      setSingleEntry(emptyEntry)
    })
  }

  return <>
    <header className="page-title">
      <div><h1>{preview ? '确认报表' : '导入 CSV'}</h1>
        <p>{preview ? '核对两期日期、来源文件和字段后保存看板。'
          : single ? '将一个周期的报表存入报表库，供后续对比和趋势分析。'
            : '上传同一站点、两个等长且不重叠周期的报表。'}</p>
      </div>
      {preview?.is_demo && <span className="chip demo">示例数据</span>}
    </header>

    <div className="segmented import-mode" role="group" aria-label="导入方式">
      <button type="button" disabled={busy} aria-pressed={!single} onClick={() => {
        if (!single) return
        reset()
        setSavedBatch(undefined)
        setMode('comparison')
      }}>两期对比</button>
      <button type="button" disabled={busy} aria-pressed={single} onClick={() => {
        if (single) return
        reset()
        setMode('single')
      }}>单期入库</button>
    </div>

    <section className="card template-card">
      <div><h2>分析模板</h2>
        <strong>{active?.name ?? '分析模板'}</strong>
        <p>{active?.description || (active
          ? '按' + (active.metrics[0]?.label ?? '指标') + '等 ' + active.metrics.length + ' 项指标分析'
          : '选择要导入的报表模板')}</p></div>
      <label className="template-picker" htmlFor={templateId}>报表模板
        <select id={templateId} value={template} disabled={busy || Boolean(preview) || Boolean(savedBatch)}
          onChange={event => setTemplate(event.target.value)}>
          {groupTemplates(templates).map(group => <optgroup label={group.category} key={group.category}>
            {group.items.map(item => <option value={item.key} key={item.key}>{item.name}</option>)}
          </optgroup>)}
        </select>
      </label>
    </section>

    {single && (savedBatch ? <section className="card">
      <h2>单期报表已存入</h2>
      <p>{periodText(savedBatch)} · {savedBatch.row_count} 行</p>
      <p className="file-name">{savedBatch.filename}</p>
      <div className="form-actions">
        <button type="button" className="button" onClick={() => setSavedBatch(undefined)}>继续导入单期</button>
        <a className="button primary" href={'#/library/' + encodeURIComponent(savedBatch.id)}>前往报表库</a>
      </div>
    </section> : <form className="card" onSubmit={importSingle} aria-busy={busy}>
      <h2>单期报表</h2>
      <div className="file-grid single-file-grid">
        <FileEntry label="单期" entry={singleEntry} onChange={setSingleEntry} disabled={busy} />
      </div>
      {error && <ErrorNotice error={error} />}
      <div className="form-actions">
        <button type="submit" className="button primary" disabled={busy || !template}>导入并存入报表库</button>
        {busy && <span role="status" className="busy-caption">正在处理…</span>}
      </div>
    </form>)}

    {!single && <form className="card" onSubmit={checkFiles} aria-busy={busy}>
      <h2>两期报表</h2>
      <p>{preview ? '已识别必需列与指标。' : '分别上传对照期和本期的 CSV。两份报表应使用同一站点和币种。'}</p>
      <div className="file-grid">
        {periods.map(period => preview
          ? <FieldConfirmation key={period} preview={preview} period={period} />
          : <FileEntry key={period} label={periodLabels[period]} entry={entries[period]} disabled={busy}
            onChange={entry => setEntries(previous => ({ ...previous, [period]: entry }))} />)}
      </div>
      {error && <ErrorNotice error={error} />}
      {preview && <details className="preview-data">
        <summary>两期数据预览</summary>
        <div className="table-wrap">
          <table>
            <thead><tr><th scope="col">指标</th><th scope="col" className="number">对照期</th>
              <th scope="col" className="number">本期</th></tr></thead>
            <tbody>{preview.metrics.map(spec => <tr key={spec.key}>
              <th scope="row">{spec.label}</th>
              <td className="number">{metricText(spec, preview.analysis.totals.previous[spec.key])}</td>
              <td className="number">{metricText(spec, preview.analysis.totals.current[spec.key])}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </details>}
      {preview && <details className="preview-data">
        <summary>存入报表库（可选）</summary>
        <p className="table-note">保存单期报表，下次只需上传新的一期，对照期直接从报表库选取。</p>
        <SaveBatchAction preview={preview} />
      </details>}
      {preview && preview.warnings.length > 0 && <section className="notice" aria-label="预览提示">
        <strong>预览提示</strong><ul>{preview.warnings.map(warning => <li key={warning}>{warning}</li>)}</ul>
      </section>}
      {preview && <div className="name-field">
        <label htmlFor={nameId}>看板名称</label>
        <input id={nameId} type="text" maxLength={80} value={name} disabled={busy}
          placeholder={preview.name} onChange={event => setName(event.target.value)} />
        <small>最多 80 个字符，留空则使用默认名称。</small>
      </div>}
      <div className="form-actions">
        {preview ? <>
          <button type="button" className="button" disabled={busy} onClick={reset}>返回导入</button>
          <button type="button" className="button primary" disabled={busy}
            onClick={() => void perform(async () => onSave(await api.save(preview, name)))}>保存并生成看板</button>
        </> : <>
          {active?.demo !== false && <button type="button" className="button" disabled={busy}
            onClick={() => void perform(async () => show(await api.demo(template || undefined)))}>使用示例数据</button>}
          <button type="submit" className="button primary" disabled={busy}>预览报表</button>
        </>}
        {busy && <span role="status" className="busy-caption">正在处理…</span>}
      </div>
    </form>}

    <section className="card">
      <h2>导入检查</h2>
      <dl className="checks">
        <div><dt>日期范围</dt><dd>{single ? '报表日期须落在所填周期内。' : '两期天数相同、日期不重叠，且本期晚于对照期。'}</dd></div>
        <div><dt>每行唯一</dt><dd>同一实体在一期内只出现一次，按日模板则每天一次。含重复广告组的报表会先合并再汇总。</dd></div>
        <div><dt>站点与币种</dt><dd>{active
          ? '此模板只接受 ' + active.site + ' 站、' + active.currency + ' 币种的报表，金额可带货币符号和千位分隔符。'
          : '所选模板决定站点与币种，两期必须一致。'}</dd></div>
      </dl>
    </section>
  </>
}
