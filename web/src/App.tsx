import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import './App.css'
import { Notifications } from './Notifications'
import { Picker, Results, Timeline } from './JobProgress'
import type { Detail, Job, Status } from './JobProgress'

let audio: AudioContext | undefined
function enableSound() {
  if (!window.AudioContext) return
  audio ??= new AudioContext()
  void audio.resume().catch(() => {})
}

function ding() {
  if (audio?.state !== 'running') return
  const note = audio.createOscillator()
  const volume = audio.createGain()
  const now = audio.currentTime
  note.frequency.value = 660
  volume.gain.setValueAtTime(0.001, now)
  volume.gain.exponentialRampToValueAtTime(0.08, now + 0.02)
  volume.gain.exponentialRampToValueAtTime(0.001, now + 0.45)
  note.connect(volume).connect(audio.destination)
  note.start(now)
  note.stop(now + 0.46)
}

const statusLabel: Record<Status, string> = {
  queued: 'Queued', running: 'Analyzing', awaiting_choice: 'Choose your clips', rendering: 'Rendering',
  interrupted: 'Interrupted', done: 'Done', error: 'Failed', cancelled: 'Cancelled',
}

type Option = readonly [value: string, label: string]
const counts = [['auto', 'Auto (choose after analysis)'], ['1', '1'], ['3', '3'], ['5', '5'], ['8', '8']] as const
const vibes = [['auto', 'Auto'], ['funny', 'Funny 😂'], ['emotional', 'Emotional 🥹'],
  ['motivational', 'Motivational 🔥'], ['philosophy', 'Philosophy 🧠'], ['controversial', 'Controversial 🌶️'],
  ['educational', 'Educational 📚'], ['storytelling', 'Story 📖']] as const
const contentTypes = [['auto', 'Auto'], ['talk', 'Talk/Podcast'], ['gaming', 'Gaming 🎮']] as const
const formats = [['vertical', 'Vertical 9:16'], ['landscape', 'Landscape 16:9'], ['square', 'Square 1:1']] as const
const gamingVibes = [['auto', 'Auto'], ['action', 'Action'], ['funny', 'Funny 😂'], ['fail', 'Fail'],
  ['clutch', 'Clutch'], ['rage', 'Rage'], ['wholesome', 'Wholesome'], ['drama', 'Drama']] as const
const lengths = [['short', 'Short 15–30s'], ['medium', 'Medium 30–45s'], ['long', 'Long 45–90s']] as const
const languages = [['auto', 'Auto'], ['roman', 'Hinglish'], ['english', 'English'], ['native', 'Native']] as const
const styles = [['bold', 'Bold'], ['clean', 'Clean'], ['neon', 'Neon']] as const
const examples = ['only the funniest roasts', 'emotional moments for Instagram']
function Options({ label, choices, initial, value, onChange, previews = false }: {
  label: string; choices: readonly Option[]; initial: string; value: string; onChange: (value: string) => void; previews?: boolean
}) {
  return <fieldset><legend>{label}</legend><div className="chips">
    {choices.map(([key, title]) => <label className={`chip ${value === key ? 'chosen' : ''} ${previews ? 'preview-chip' : ''}`} key={key}>
      <input type="radio" name={label} value={key} checked={value === key} onChange={() => onChange(key)} />
      {previews && <span className={`sample ${key}`} aria-hidden="true">Make it <b>count.</b></span>}
      <span>{title}</span>{key === initial && label !== 'Clips' && <small>AI pick</small>}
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
  const [content, setContent] = useState('auto')
  const [format, setFormat] = useState('vertical')
  const [chat, setChat] = useState<File | null>(null)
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
    if (chat) data.set('chat', chat)
    for (const [key, value] of Object.entries({ content, format, clips: count, vibe, length, style, instructions,
      captions: language === 'auto' ? 'roman' : language })) data.set(key, value)
    enableSound()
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
      <Options label="Content" choices={contentTypes} initial="auto" value={content} onChange={next => {
        setContent(next)
        if (!(next === 'gaming' ? gamingVibes : vibes).some(([value]) => value === vibe)) setVibe('auto')
      }} />
      <Options label="Format" choices={formats} initial="" value={format} onChange={setFormat} />
      <Options label="Clips" choices={counts} initial="auto" value={count} onChange={setCount} />
      <Options label="Vibe" choices={content === 'gaming' ? gamingVibes : vibes} initial="auto" value={vibe} onChange={setVibe} />
      <Options label="Target length" choices={lengths} initial="medium" value={length} onChange={setLength} />
      <Options label="Caption style" choices={styles} initial="bold" value={style} onChange={setStyle} previews />
      <Options label="Captions language" choices={languages} initial="auto" value={language} onChange={setLanguage} />
      <details><summary>Advanced</summary>
        <label className="instruction-label" htmlFor="chat">Chat replay file <span>(optional)</span></label>
        <input id="chat" type="file" accept=".json,.jsonl,.ndjson" onChange={e => setChat(e.target.files?.[0] ?? null)} />
      </details>
    </div>
    {error && <p role="alert" className="notice">{error}</p>}
    <button className="primary" disabled={busy}>{busy ? 'Submitting video…' : 'Make clips →'}</button>
  </form>
}

type MoreQuery = { vibes: string[]; instructions: string }

function FindMore({ reserve, busy, search, reveal, gaming }: {
  reserve: number; gaming: boolean; busy: boolean; search: (query: MoreQuery) => void; reveal: () => void
}) {
  const [selected, setSelected] = useState<string[]>([])
  const [instructions, setInstructions] = useState('')
  return <section className="find-more">
    <h2>Find more clips</h2>
    <fieldset disabled={busy}><legend>Vibes</legend><div className="chips">
      {(gaming ? gamingVibes : vibes).filter(([v]) => v !== 'auto').map(([v, label]) =>
        <label key={v} className={`chip ${selected.includes(v) ? 'chosen' : ''}`}>
          <input type="checkbox" checked={selected.includes(v)} onChange={e =>
            setSelected(e.target.checked ? [...selected, v] : selected.filter(item => item !== v))} />{label}
        </label>)}
    </div></fieldset>
    <label className="instruction-label" htmlFor="more-instructions">Instructions <span>(optional)</span></label>
    <input id="more-instructions" className="instructions" value={instructions} disabled={busy}
      placeholder="What else should we look for?" onChange={e => setInstructions(e.target.value)} />
    <div className="quick-picks">
      <button disabled={busy} onClick={() => search({ vibes: selected, instructions })}>Find more →</button>
      {reserve > 0 && <button disabled={busy} onClick={reveal}>Show more (free)</button>}
    </div>
    <small className="muted">Find more scans about 10% of a long transcript. Short videos may use a larger share.</small>
  </section>
}

function JobView({ job, refresh, newJob }: { job: Detail; refresh: () => void; newJob: () => void }) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState<'cancel' | 'remove' | null>(null)
  const live = ['queued', 'running', 'rendering'].includes(job.status)
  const previous = useRef(job.status)
  const pct = job.progress[job.progress.length - 1]?.pct ?? 0
  useEffect(() => {
    const title = document.title
    document.title = job.status === 'done' ? '✅ Clips ready' : live ? `(${pct}%) ${statusLabel[job.status]}…` : statusLabel[job.status]
    if (job.status === 'done' && previous.current !== 'done') ding()
    previous.current = job.status
    return () => { document.title = title }
  }, [job.status, live, pct])
  async function advance(action: 'render' | 'retry' | 'more' | 'show-more', data?: MoreQuery | { clips: number[] }) {
    setPending(true)
    setError('')
    try {
      await read(`/api/jobs/${job.id}/${action}`, { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
      refresh()
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not update this job.') }
    finally { setPending(false) }
  }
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
    <Notifications id={job.id} active={live || job.status === 'awaiting_choice'} />
    <div className="progress-panel">
      <Timeline job={job} />
      {job.status === 'interrupted' && <button className="primary" disabled={pending} onClick={() => advance('retry')}>Retry</button>}
      {job.error && <p className="notice" role="alert">{job.error}</p>}
      {confirm ? <div className="confirm"><span>{confirm === 'cancel' ? 'Stop processing this video?' : 'Remove this job and its files?'}</span>
        <button disabled={pending} onClick={remove}>{confirm === 'cancel' ? 'Yes, cancel' : 'Yes, remove'}</button>
        <button onClick={() => setConfirm(null)}>Keep job</button></div> :
        <button className="text-button" onClick={() => setConfirm(live ? 'cancel' : 'remove')}>{live ? 'Cancel job' : 'Remove job'}</button>}
      {error && <p role="alert">{error}</p>}
    </div>
    {(job.status === 'done' || job.status === 'awaiting_choice') && <FindMore gaming={job.content === 'gaming'} reserve={job.reserve_count ?? 0}
      busy={pending} search={query => advance('more', query)} reveal={() => advance('show-more')} />}
    {job.status === 'awaiting_choice' && <Picker key={job.new_from ?? 0} job={job} busy={pending}
      choose={clips => advance('render', { clips })} />}
    {job.status !== 'awaiting_choice' && job.suggested && <p className="recommendation">
      <strong>AI recommends {job.suggested.count}</strong> — {job.suggested.why}</p>}
    {(job.status === 'rendering' || !live && job.status !== 'awaiting_choice' || job.clips.length > 0) && <Results job={job} />}
  </section>
}

function selectedId() { return location.pathname.match(/^\/job\/([a-zA-Z0-9-]+)\/?$/)?.[1] ?? location.hash.match(/^#job\/([a-zA-Z0-9-]+)$/)?.[1] ?? '' }

export default function App() {
  const [id, setId] = useState(selectedId)
  const sessionJobs = useRef(new Set<string>())
  const [jobs, setJobs] = useState<Job[]>([])
  const [job, setJob] = useState<Detail | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const refresh = useCallback(() => setRevision(r => r + 1), [])
  const navigate = (next: string) => { window.history.pushState(null, '', next ? `/job/${next}` : '/'); setId(next); window.scrollTo(0, 0) }
  useEffect(() => {
    const changed = () => setId(selectedId())
    if (location.hash.startsWith('#job/') && selectedId()) window.history.replaceState(null, '', '/job/' + selectedId())
    window.addEventListener('pointerdown', enableSound, { once: true })
    window.addEventListener('keydown', enableSound, { once: true })
    window.addEventListener('popstate', changed)
    return () => {
      window.removeEventListener('popstate', changed)
      window.removeEventListener('pointerdown', enableSound)
      window.removeEventListener('keydown', enableSound)
    }
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const init = { signal: controller.signal }
        const history = await read<Job[]>('/api/jobs', init)
        if (controller.signal.aborted) return
        setJobs(history.filter(item => {
          if (sessionJobs.current.has(item.id)) return true
          try { return localStorage.getItem('clipforge:job:' + item.id) === '1' }
          catch { return false }
        }))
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
    <a className="brand" href="/" aria-label="ClipForge home"><span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>ClipForge</a>
    <span className="local"><i /> Local workspace</span>
  </div></header>
    <main className="workspace"><div className="editor">
      {error && <p role="alert" className="notice">{error} <button onClick={refresh}>Retry</button>{id && <button onClick={() => navigate('')}>New job</button>}</p>}
      {!id ? <Studio onCreated={created => {
        sessionJobs.current.add(created)
        try { localStorage.setItem('clipforge:job:' + created, '1') }
        catch { /* The direct link still works with storage disabled. */ }
        navigate(created)
      }} /> : job?.id === id ? <JobView key={id} job={job} refresh={refresh} newJob={() => navigate('')} />
        : <p aria-live="polite">{error ? 'Job unavailable.' : 'Loading job…'}</p>}
    </div><aside className="history"><div className="history-head"><h2>History</h2><span className="counter">{jobs.length}</span></div>
      {!jobs.length ? <div className="history-empty"><div className="film" aria-hidden="true"><i /></div>
        <strong>{loaded ? 'No jobs yet' : error ? 'History unavailable' : 'Loading history…'}</strong>
        {loaded && <p>Your videos and clips will appear here.</p>}</div> :
        <ul>{jobs.map(j => <li key={j.id}><a href={`/job/${j.id}`} aria-current={j.id === id ? 'page' : undefined} onClick={e => {
          if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) { e.preventDefault(); navigate(j.id) }
        }}>
          <strong>{j.name}</strong><span>{new Date(j.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} · {statusLabel[j.status]}</span>
        </a></li>)}</ul>}
    </aside></main></>
}
