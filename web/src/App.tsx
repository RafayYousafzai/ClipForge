import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import './App.css'

type Status = 'queued' | 'running' | 'done' | 'error' | 'cancelled'
type Job = { id: string; name: string; created_at: string; status: Status; error: string | null }
type EventLine = { stage: string; pct: number; message: string; clip?: number; result?: unknown }
type Detail = Job & {
  progress: EventLine[]
  suggested: { count: number; vibe: string; why: string } | null
  clips: { title: string; hook: string; score: number; reason: string; url: string }[]
}
type Option = readonly [value: string, label: string]
const counts = [['auto', 'Auto (AI decides)'], ['1', '1'], ['3', '3'], ['5', '5'], ['8', '8']] as const
const vibes = [['auto', 'Auto'], ['funny', 'Funny 😂'], ['emotional', 'Emotional 🥹'],
  ['motivational', 'Motivational 🔥'], ['philosophy', 'Philosophy 🧠'], ['controversial', 'Controversial 🌶️'],
  ['educational', 'Educational 📚'], ['storytelling', 'Story 📖']] as const
const lengths = [['short', 'Short 15–30s'], ['medium', 'Medium 30–45s'], ['long', 'Long 45–90s']] as const
const languages = [['auto', 'Auto'], ['roman', 'Hinglish'], ['english', 'English'], ['native', 'Native']] as const
const styles = [['bold', 'Bold'], ['clean', 'Clean'], ['neon', 'Neon']] as const
const examples = ['only the funniest roasts', 'emotional moments for Instagram']
const statusLabel: Record<Status, string> = { queued: 'Queued', running: 'In progress', done: 'Done', error: 'Failed', cancelled: 'Cancelled' }

function Options({ label, choices, initial, value, onChange, previews = false }: {
  label: string; choices: readonly Option[]; initial: string; value: string; onChange: (value: string) => void; previews?: boolean
}) {
  return <fieldset><legend>{label}</legend><div className="chips">
    {choices.map(([key, title]) => <label className={`chip ${value === key ? 'chosen' : ''} ${previews ? 'preview-chip' : ''}`} key={key}>
      <input type="radio" name={label} value={key} checked={value === key} onChange={() => onChange(key)} />
      {previews && <span className={`sample ${key}`} aria-hidden="true">Make it <b>count.</b></span>}
      <span>{title}</span>{key === initial && <small>AI pick</small>}
    </label>)}
  </div></fieldset>
}

async function read<T,>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init)
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${response.status})`)
  }
  return response.json()
}

function Studio({ onCreated }: { onCreated: (id: string) => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [url, setUrl] = useState('')
  const [instructions, setInstructions] = useState('')
  const [count, setCount] = useState('auto')
  const [vibe, setVibe] = useState('auto')
  const [length, setLength] = useState('medium')
  const [style, setStyle] = useState('bold')
  const [language, setLanguage] = useState('auto')
  const [example, setExample] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [drag, setDrag] = useState(false)
  const picker = useRef<HTMLInputElement>(null)
  useEffect(() => {
    const timer = window.setInterval(() => setExample(i => (i + 1) % examples.length), 4000)
    return () => window.clearInterval(timer)
  }, [])
  function choose(next: File) {
    setFile(next)
    setUrl('')
    setError('')
  }
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    if (!file && !url.trim()) { setError('Paste a video link or choose a file to get started.'); return }
    const data = new FormData()
    if (file) data.set('file', file)
    else data.set('url', url.trim())
    for (const [key, value] of Object.entries({ clips: count, vibe, length, style, instructions,
      captions: language === 'auto' ? 'roman' : language })) data.set(key, value)
    setBusy(true)
    setError('')
    try {
      const job = await read<{ id: string }>('/api/jobs', { method: 'POST', body: data })
      onCreated(job.id)
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not submit video.'); setBusy(false) }
  }
  return <form onSubmit={submit}>
    <h1>Long video in.<br /><em>Viral clips out.</em></h1>
    <div className={`source ${drag ? 'dragging' : ''}`} onDragOver={e => { e.preventDefault(); setDrag(true) }}
      onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDrag(false) }}
      onDrop={e => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files[0]) choose(e.dataTransfer.files[0]) }}>
      <div className="source-row">
        <span className="link-icon" aria-hidden="true">↗</span>
        {file ? <div className="file-name"><strong>{file.name}</strong> <button type="button" onClick={() => setFile(null)} aria-label="Remove selected file">×</button></div>
          : <input type="url" aria-label="Video link" placeholder="Paste a video link…" value={url} onChange={e => setUrl(e.target.value)} />}
      </div>
      <div className="upload-row"><button className="upload" type="button" onClick={() => picker.current?.click()}><span aria-hidden="true">↑</span> Upload video</button>
        <span>or drop a file here</span></div>
      <input ref={picker} hidden type="file" accept="video/*,.mkv,.webm,.mov" onChange={e => {
        if (e.target.files?.[0]) choose(e.target.files[0]); e.target.value = ''
      }} />
    </div>
    <label className="instruction-label" htmlFor="instructions">Tell the AI what you want <span>(optional)</span></label>
    <input id="instructions" className="instructions" placeholder={examples[example]} value={instructions} onChange={e => setInstructions(e.target.value)} />
    <div className="settings">
      <Options label="Clips" choices={counts} initial="auto" value={count} onChange={setCount} />
      <Options label="Vibe" choices={vibes} initial="auto" value={vibe} onChange={setVibe} />
      <Options label="Length" choices={lengths} initial="medium" value={length} onChange={setLength} />
      <Options label="Caption style" choices={styles} initial="bold" value={style} onChange={setStyle} previews />
      <Options label="Captions language" choices={languages} initial="auto" value={language} onChange={setLanguage} />
    </div>
    {error && <p role="alert" className="notice">{error}</p>}
    <button className="primary" disabled={busy}>{busy ? 'Submitting video…' : 'Make clips →'}</button>
  </form>
}

const steps = [['download', 'Prepare video'], ['transcribe', 'Transcribe'], ['select', 'Pick moments'],
  ['cut', 'Cut'], ['track', 'Track faces'], ['render', 'Render']] as const

function JobView({ job, refresh, newJob }: { job: Detail; refresh: () => void; newJob: () => void }) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState<'cancel' | 'remove' | null>(null)
  const live = job.status === 'running' || job.status === 'queued'
  const last = job.progress[job.progress.length - 1]
  const current = [...job.progress].reverse().find(e => steps.some(([key]) => key === e.stage))
  const clip = current?.clip
  const position = steps.findIndex(([key]) => key === current?.stage)
  const recommendation = job.suggested
  let message = last?.message ?? (job.status === 'queued' ? 'Waiting in queue' : 'Starting CLI…')
  if (job.status === 'cancelled') message = 'Job cancelled'
  if (job.status === 'error') message = 'Processing stopped'
  async function remove() {
    setPending(true)
    try {
      const result = await read<{ status: string }>(`/api/jobs/${job.id}?action=${confirm}`, { method: 'DELETE' })
      if (result.status === 'removed') newJob()
      else refresh()
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not update this job.') }
    finally { setPending(false); setConfirm(null) }
  }
  return <section className="job-view">
    <button className="text-button" onClick={newJob}>← New job</button>
    <h1>{statusLabel[job.status]}<em>.</em></h1><p className="job-name">{job.name}</p>
    <div className="progress-panel">
      <div className="progress-top"><strong>{message}</strong>
        <span>{last?.pct ?? 0}%</span></div>
      <progress aria-label="Job progress" value={last?.pct ?? 0} max={100} />
      <ol className="steps">{steps.map(([key, label], i) => {
        const seen = job.progress.some(e => e.stage === key && (i < 3 || e.clip === clip))
        const complete = seen && (i < position || job.status === 'done' || (key === 'render' && !!current?.result))
        return <li className={complete ? 'complete' : live && i === position ? 'current' : ''} key={key}>
          <span aria-hidden="true">{complete ? '✓' : '○'}</span>{label}{i >= 3 && clip ? ` · clip ${clip}` : ''}
        </li>
      })}</ol>
      {job.error && <p className="notice" role="alert">{job.error}</p>}
      {confirm ? <div className="confirm"><span>{confirm === 'cancel' ? 'Stop processing this video?' : 'Remove this job and its files?'}</span>
        <button disabled={pending} onClick={remove}>{confirm === 'cancel' ? 'Yes, cancel' : 'Yes, remove'}</button>
        <button onClick={() => setConfirm(null)}>Keep job</button></div> :
        <button className="text-button" onClick={() => setConfirm(live ? 'cancel' : 'remove')}>{live ? 'Cancel job' : 'Remove job'}</button>}
      {error && <p role="alert">{error}</p>}
    </div>
    {recommendation && <p className="recommendation"><strong>AI suggests: {recommendation.count} {recommendation.vibe} {recommendation.count === 1 ? 'clip' : 'clips'}</strong> — {recommendation.why}</p>}
    <h2>Clips <span className="counter">{job.clips.length}</span></h2>
    {job.clips.length === 0 && <p className="muted">{live ? 'Your clips will appear here as each render finishes.' : 'No finished clips.'}</p>}
    <div className="clip-grid">{job.clips.map(c => <article className="clip-card" key={c.url}>
      <video src={c.url} controls playsInline preload="metadata" aria-label={c.title} />
      <div className="clip-info"><span className="score">{c.score}/100</span><h3>{c.hook}</h3>
        <p className="clip-title">{c.title}</p><p>{c.reason}</p><a href={c.url} download>Download ↓</a></div>
    </article>)}</div>
  </section>
}

function selectedId() { return location.hash.match(/^#job\/([a-zA-Z0-9-]+)$/)?.[1] ?? '' }

export default function App() {
  const [id, setId] = useState(selectedId)
  const [jobs, setJobs] = useState<Job[]>([])
  const [job, setJob] = useState<Detail | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const refresh = useCallback(() => setRevision(r => r + 1), [])
  const navigate = (next: string) => { location.hash = next ? `job/${next}` : ''; window.scrollTo(0, 0) }
  useEffect(() => {
    const changed = () => setId(selectedId())
    window.addEventListener('hashchange', changed)
    return () => window.removeEventListener('hashchange', changed)
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const init = { signal: controller.signal }
        const history = await read<Job[]>('/api/jobs', init)
        if (controller.signal.aborted) return
        setJobs(history)
        setLoaded(true)
        const exists = history.some(item => item.id === id)
        const detail = exists ? await read<Detail>(`/api/jobs/${id}`, init) : null
        if (!controller.signal.aborted) {
          setJob(detail)
          setError(id && !exists ? 'This job is no longer in history.' : '')
        }
      } catch (err) {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Could not reach ClipForge.')
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(poll, 1500)
      }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [id, revision])

  return <><header className="topbar"><div className="top-inner">
    <a className="brand" href="#" aria-label="ClipForge home"><span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>ClipForge</a>
    <span className="local"><i /> Local workspace</span>
  </div></header>
    <main className="workspace"><div className="editor">
      {error && <p role="alert" className="notice">{error} <button onClick={refresh}>Retry</button>{id && <button onClick={() => navigate('')}>New job</button>}</p>}
      {!id ? <Studio onCreated={navigate} /> : job?.id === id ? <JobView key={id} job={job} refresh={refresh} newJob={() => navigate('')} />
        : <p aria-live="polite">{error ? 'Job unavailable.' : 'Loading job…'}</p>}
    </div><aside className="history"><div className="history-head"><h2>History</h2><span className="counter">{jobs.length}</span></div>
      {!jobs.length ? <div className="history-empty"><div className="film" aria-hidden="true"><i /></div>
        <strong>{loaded ? 'No jobs yet' : error ? 'History unavailable' : 'Loading history…'}</strong>
        {loaded && <p>Your videos and clips will appear here.</p>}</div> :
        <ul>{jobs.map(j => <li key={j.id}><a href={`#job/${j.id}`} aria-current={j.id === id ? 'page' : undefined} onClick={() => window.scrollTo(0, 0)}>
          <strong>{j.name}</strong><span>{new Date(j.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} · {statusLabel[j.status]}</span>
        </a></li>)}</ul>}
    </aside></main></>
}
