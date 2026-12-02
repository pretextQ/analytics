import { useEffect, useId, useState } from 'react'
import type { Batch, Dashboard, Preview } from './api'
import { api } from './api'
import { ErrorNotice } from './ImportFlow'
import { periodText } from './format'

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
          {groups.map(([template, list]) => <section className="card" key={template}>
            <h2>{list[0].template_name}</h2>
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
          </section>)}
        </>}
  </>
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
