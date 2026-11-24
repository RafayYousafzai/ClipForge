import { useCallback, useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import type { FormEvent, ReactNode } from 'react'
import './App.css'
import { BrandPage, BrandSelect } from './Brand'
import { originalFile, prepareUpload, transfer } from './upload'
import { Notifications } from './Notifications'
import { Analysis, JobSummary, Picker, Results, Timeline, UploadProgress, uploadPercent } from './JobProgress'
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
  uploading: 'Uploading', upload_failed: 'Upload failed', queued: 'Queued', running: 'Analyzing', awaiting_choice: 'Choose your clips', rendering: 'Rendering',
  interrupted: 'Interrupted', done: 'Done', error: 'Failed', cancelled: 'Cancelled', expired: 'Expired',
}

type Option = readonly [value: string, label: string]
const counts = [['auto', 'Auto'], ['1', '1'], ['3', '3'], ['5', '5'], ['8', '8']] as const
const vibes = [['auto', 'Auto'], ['funny', 'Funny 😂'], ['emotional', 'Emotional 🥹'],
  ['motivational', 'Motivational 🔥'], ['philosophy', 'Philosophy 🧠'], ['controversial', 'Controversial 🌶️'],
  ['educational', 'Educational 📚'], ['storytelling', 'Story 📖']] as const
const contentTypes = [['auto', 'Auto'], ['talk', 'Talk/Podcast'], ['gaming', 'Gaming 🎮']] as const
const formats = [['vertical', 'Vertical 9:16'], ['landscape', 'Landscape 16:9'], ['square', 'Square 1:1']] as const
const gamingVibes = [['auto', 'Auto'], ['action', 'Action'], ['funny', 'Funny 😂'], ['fail', 'Fail'],
  ['clutch', 'Clutch'], ['rage', 'Rage'], ['wholesome', 'Wholesome'], ['drama', 'Drama']] as const
const lengths = [['short', 'Short 15–30s'], ['medium', 'Medium 30–45s'], ['long', 'Long 45–90s']] as const
const languages = [['auto', 'Auto'], ['roman', 'Hinglish'], ['english', 'English'], ['native', 'Native']] as const
const styles = [['bold', 'Viral Bold'], ['clean', 'Editorial'], ['pill', 'Soft Pill'], ['kinetic', 'Kinetic'], ['neon', 'Neon']] as const
const hookStyles = [['auto', 'Auto'], ['editorial', 'Editorial'], ['glass', 'Glass'], ['pill', 'Pill'], ['off', 'Off']] as const
const effectLevels = [['calm', 'Calm'], ['balanced', 'Balanced'], ['hype', 'Hype']] as const
const musicModes = [['auto', 'Auto'], ['off', 'Off (Clean)'], ['hype', 'Hype'], ['funny', 'Funny'], ['emotional', 'Emotional'], ['chill', 'Chill']] as const
const qualityModes = [['draft', 'Preview (540p · fast)'], ['hd', 'Full HD (1080p)']] as const
const aiModes = [['best', 'Best (Opus)'], ['fast', 'Fast (Sonnet)']] as const
type CustomTrack = { id: string; name: string; label: string; size: number }
type Polish = { effects: string; music: string; brand: string; hook_style: string; quality: 'draft' | 'hd' }

function MusicSelector({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [tracks, setTracks] = useState<CustomTrack[]>([])
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')
  const picker = useRef<HTMLInputElement>(null)
  useEffect(() => {
    const controller = new AbortController()
    fetch(window.location.origin + '/api/music', { signal: controller.signal })
      .then(r => r.ok ? r.json() : null)
      .then(data => { if (data?.tracks && !controller.signal.aborted) setTracks(data.tracks) })
      .catch(() => {})
    return () => controller.abort()
  }, [])
  async function upload(file: File) {
    setUploading(true)
    setError('')
    try {
      const form = new FormData()
      form.set('file', file)
      const res = await fetch(window.location.origin + '/api/music', { method: 'POST', body: form })
      const body = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Could not upload audio track.')
      setTracks(body.tracks ?? [])
      if (body.id) onChange(body.id)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not upload audio track.')
    } finally {
      setUploading(false)
    }
  }
  async function remove(track: CustomTrack) {
    setError('')
    try {
      const res = await fetch(window.location.origin + '/api/music/' + encodeURIComponent(track.name), { method: 'DELETE' })
      const body = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Could not remove track.')
      setTracks(body.tracks ?? [])
      if (value === track.id) onChange('auto')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not remove track.')
    }
  }
  return <div className="field" role="radiogroup" aria-label="Music">
    <span className="field-name">Music</span>
    <div className="chips">
      {musicModes.map(([key, title]) => <label className={`chip ${value === key ? 'chosen' : ''}`} key={key}>
        <input type="radio" name="Music" value={key} checked={value === key} onChange={() => onChange(key)} />
        <span>{title}</span>
      </label>)}
      {tracks.map(t => <label className={`chip ${value === t.id ? 'chosen' : ''}`} key={t.id}>
        <input type="radio" name="Music" value={t.id} checked={value === t.id} onChange={() => onChange(t.id)} />
        <span>♪ {t.label}</span>
        <button type="button" className="chip-remove" aria-label={`Delete ${t.label}`} onClick={e => { e.preventDefault(); e.stopPropagation(); void remove(t) }}>×</button>
      </label>)}
      <button type="button" className="music-upload" disabled={uploading} onClick={() => picker.current?.click()}>
        {uploading ? 'Uploading…' : '+ Upload track'}
      </button>
      <input ref={picker} hidden type="file" accept=".mp3,.wav,.m4a,audio/mpeg,audio/wav,audio/mp4" onChange={e => {
        if (e.target.files?.[0]) void upload(e.target.files[0])
        e.target.value = ''
      }} />
      {error && <small role="alert">{error}</small>}
    </div>
  </div>
}

function EditingOptions({ value, change }: { value: Polish; change: (next: Polish) => void }) {
  return <>
    <Options label="Quality" choices={qualityModes} initial="" value={value.quality} onChange={q => change({ ...value, quality: q as 'draft' | 'hd' })} />
    <Options label="Hook card" choices={hookStyles} initial="auto" value={value.hook_style} onChange={hook_style => change({ ...value, hook_style })} />
    <Options label="Effects" choices={effectLevels} initial="" value={value.effects} onChange={effects => change({ ...value, effects })} />
    <MusicSelector value={value.music} onChange={music => change({ ...value, music })} />
    <BrandSelect value={value.brand} onChange={brand => change({ ...value, brand })} />
  </>
}

const examples = ['only the funniest roasts', 'emotional moments for Instagram']
function Options({ label, choices, initial, value, onChange, previews = false, wide = false }: {
  label: string; choices: readonly Option[]; initial: string; value: string; onChange: (value: string) => void; previews?: boolean; wide?: boolean
}) {
  return <div className={wide ? 'field wide' : 'field'} role="radiogroup" aria-label={label}><span className="field-name">{label}</span><div className="chips">
    {choices.map(([key, title]) => <label className={`chip ${value === key ? 'chosen' : ''} ${previews ? 'preview-chip' : ''}`} key={key}>
      <input type="radio" name={label} value={key} checked={value === key} onChange={() => onChange(key)} />
      {previews && <span className={`sample ${key}`} aria-hidden="true">Make it <b>count.</b></span>}
      <span>{title}</span>{key === initial && label !== 'Clips' && <small>AI pick</small>}
    </label>)}
  </div></div>
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return <section className="group"><h3>{title}</h3>{children}</section>
}

function LookOptions({ value, change }: { value: Output; change: (next: Output) => void }) {
  return <Group title="How it looks">
    <Options label="Format" choices={formats} initial="" value={value.format} onChange={format => change({ ...value, format })} />
    <Options label="Caption style" choices={styles} initial="" value={value.style} onChange={style => change({ ...value, style })} previews />
    <Options label="Captions" choices={languages} initial="auto" value={value.captions} onChange={captions => change({ ...value, captions })} />
    <EditingOptions value={value} change={polish => change({ ...value, ...polish })} />
  </Group>
}

async function read<T,>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(typeof url === 'string' && url.startsWith('/') ? window.location.origin + url : url, init)
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${response.status})`)
  }
  return response.json()
}

type Video = { key: string; name: string; size: number; duration: number | null; added: number; jobs: number; last_job: { id: string } | null }

function gb(bytes: number) { return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB` }
function clock(seconds: number | null) {
  if (!seconds) return '—'
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds % 3600 / 60), sec = Math.floor(seconds % 60)
  return h ? `${h}h ${m}m` : m ? `${m}m ${sec}s` : `${sec}s`
}

function Library({ selected, onSelect }: { selected: string; onSelect: (video: Video | null) => void }) {
  const [videos, setVideos] = useState<Video[]>([])
  const [free, setFree] = useState<number | null>(null)
  const [confirm, setConfirm] = useState('')
  const [allVideos, setAllVideos] = useState(false)
  const load = () => read<{ videos: Video[]; free_bytes: number }>('/api/library')
    .then(data => { setVideos(data.videos); setFree(data.free_bytes) }).catch(() => {})
  useEffect(() => { load() }, [])
  async function remove(key: string) {
    try { await read(`/api/library/${key}`, { method: 'DELETE' }) } catch { /* shown by reload */ }
    if (selected === key) onSelect(null)
    setConfirm('')
    load()
  }
  if (!videos.length) return null
  return <section className="library" id="your-videos">
    <div className="panel-head"><h2>Your videos</h2><span className="counter">{videos.length}</span></div>
    <p className="panel-note">Reuse without uploading again. Clips and videos stay until you delete them.
      {free !== null && <span className={free < 10e9 ? 'disk low' : 'disk'}> {gb(free)} free{free < 10e9 && ' — delete old videos'}</span>}</p>
    <div className="library-list">{(allVideos ? videos : videos.slice(0, 4)).map(v => <article key={v.key} className={`video-row ${selected === v.key ? 'chosen' : ''}`}>
      <div className="video-meta"><strong title={v.name}>{displayTitle(v.name)}</strong>
        <span>{clock(v.duration)} · {gb(v.size)} · {new Date(v.added * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}{v.jobs ? ` · ${v.jobs} ${v.jobs === 1 ? 'job' : 'jobs'}` : ''}</span></div>
      <div className="video-actions">
        <button type="button" className="primary small" onClick={() => { onSelect(selected === v.key ? null : v); window.scrollTo({ top: 0, behavior: 'smooth' }) }}>{selected === v.key ? 'Selected ✓' : 'Use'}</button>
        {v.last_job && <a className="compact-button" href={`/job/${v.last_job.id}`}>Last job</a>}
        {confirm === v.key ? <><button type="button" className="compact-button danger" onClick={() => remove(v.key)}>Yes, delete</button>
          <button type="button" className="compact-button" onClick={() => setConfirm('')}>Keep</button></>
          : <button type="button" className="compact-button" onClick={() => setConfirm(v.key)}>Delete</button>}
      </div></article>)}</div>
    {videos.length > 4 && <button className="compact-button show-all" onClick={() => setAllVideos(!allVideos)}>{allVideos ? 'Show less' : `Show all ${videos.length}`}</button>}
  </section>
}

function Studio({ onCreated, video, setVideo }: { onCreated: (id: string, file?: File) => void; video: Video | null; setVideo: (v: Video | null) => void }) {
  const [file, setFile] = useState<File | null>(null)
  useEffect(() => { if (video) { setFile(null); setUrl('') } }, [video])
  const [content, setContent] = useState('auto')
  const [format, setFormat] = useState('vertical')
  const [polish, setPolish] = useState<Polish>({ effects: 'balanced', music: 'auto', brand: 'default', hook_style: 'auto', quality: 'draft' })
  const [aiMode, setAiMode] = useState<'best' | 'fast'>('best')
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
    setVideo(null)
    setUrl('')
    setError('')
  }
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    if (!file && !url.trim() && !video) { setError('Paste a video link, choose a file, or pick one of your videos.'); return }
    const options = { ...polish, content, format, clips: count, vibe, length, style, instructions,
      fast: aiMode === 'fast', captions: language === 'auto' ? 'roman' : language }
    enableSound()
    setBusy(true)
    setError('')
    try {
      if (file) {
        onCreated(await prepareUpload(file, options, chat), file)
        return
      }
      const data = new FormData()
      if (video) data.set('library', video.key)
      else data.set('url', url.trim())
      if (chat) data.set('chat', chat)
      for (const [key, value] of Object.entries(options)) data.set(key, String(value))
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
        {video ? <div className="file-name"><strong>{displayTitle(video.name)}</strong> <span className="muted">· from your videos</span> <button type="button" onClick={() => setVideo(null)} aria-label="Clear selected video">×</button></div>
          : file ? <div className="file-name"><strong>{file.name}</strong> <button type="button" onClick={() => setFile(null)} aria-label="Remove selected file">×</button></div>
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
    <div className="groups">
      <Group title="What to find">
        <Options label="Content" choices={contentTypes} initial="auto" value={content} onChange={next => {
          setContent(next)
          if (!(next === 'gaming' ? gamingVibes : vibes).some(([value]) => value === vibe)) setVibe('auto')
        }} />
        <Options label="Vibe" choices={content === 'gaming' ? gamingVibes : vibes} initial="auto" value={vibe} onChange={setVibe} />
        <Options label="Clips" choices={counts} initial="auto" value={count} onChange={setCount} />
        <Options label="Length" choices={lengths} initial="medium" value={length} onChange={setLength} />
        <Options label="AI speed" choices={aiModes} initial="" value={aiMode} onChange={v => setAiMode(v as 'best' | 'fast')} />
      </Group>
      <LookOptions value={{ ...polish, format, style, captions: language }} change={next => {
        setFormat(next.format); setStyle(next.style); setLanguage(next.captions)
        setPolish({ effects: next.effects, music: next.music, brand: next.brand, hook_style: next.hook_style, quality: next.quality })
      }} />
    </div>
    <div className="advanced">
      <details><summary>Advanced</summary>
        <label className="instruction-label" htmlFor="chat">Chat replay file <span>(optional)</span></label>
        <input id="chat" type="file" accept=".json,.jsonl,.ndjson" onChange={e => setChat(e.target.files?.[0] ?? null)} />
      </details>
    </div>
    {error && <p role="alert" className="notice">{error}</p>}
    <button className="primary" disabled={busy}>{busy ? 'Submitting video…' : 'Make clips →'}</button>
  </form>
}

type MoreQuery = { vibes: string[]; instructions: string; length?: string; output?: Output }

type Output = Polish & { format: string; style: string; captions: string }

function MakeMore({ job, busy, output, setOutput, search, remake }: {
  job: Detail; busy: boolean; output: Output; setOutput: (o: Output) => void
  search: (query: MoreQuery) => void; remake: () => void
}) {
  const gaming = job.content === 'gaming'
  const [vibe, setVibe] = useState('')
  const [instructions, setInstructions] = useState('')
  const made = new Set(job.clips.map(c => c.index)).size
  const vibeChoices: Option[] = [['', made ? 'Same clips' : 'Best moments'], ...(gaming ? gamingVibes : vibes).filter(([v]) => v !== 'auto')]
  const [length, setLength] = useState(job.options?.length ?? 'medium')
  const fresh = vibe !== '' || instructions.trim() !== '' || made === 0 || length !== (job.options?.length ?? 'medium')
  return <section className="make-more" id="make-more">
    <h2>Make more clips from this video</h2>
    <p className="muted">Uses the same transcript — no re-upload, much faster.</p>
    <div className="groups">
      <Group title="What to find">
        <Options label="Moments" choices={vibeChoices} initial="" value={vibe} onChange={setVibe} />
        <Options label="Length" choices={lengths} initial="" value={length} onChange={setLength} />
        <div className="field"><label className="field-name" htmlFor="make-instructions">Instructions</label>
          <input id="make-instructions" className="instructions" value={instructions} disabled={busy}
            placeholder="optional — e.g. only the funniest fails" onChange={e => setInstructions(e.target.value)} /></div>
      </Group>
      <LookOptions value={output} change={setOutput} />
    </div>
    <div className="make-more-action">
      <button className="primary" disabled={busy || (!fresh && made === 0)}
        onClick={() => fresh ? search({ vibes: vibe ? [vibe] : [], instructions, length }) : remake()}>Make clips →</button>
      <span className="muted">{fresh ? 'Finds new moments — you choose which to make.' : `Re-makes this job's ${made} ${made === 1 ? 'clip' : 'clips'} with the settings above.`}</span>
    </div>
  </section>
}

function displayTitle(name: string) {
  if (/^https?:\/\//i.test(name)) return name
  const title = name.replace(/\.(mp4|m4v|mov|mkv|webm|avi|mpeg|mpg)$/i, '')
    .replace(/^(?:[a-z0-9.-]+\.(?:com|net|org)_+)/i, '')
    .replace(/^YouTube_Media_(?:[\w-]{11}_)?/i, '')
    .replace(/^[\w-]{11}_(?=.)/, id => /[\d_-]/.test(id.slice(0, -1)) ? '' : id)
    .replace(/(?:[_ -]\d{3})?[_ -]+(?:\d{3,4}p(?:\d{2})?|[48]k)$/i, '')
    .replace(/\s*\[[\w-]{11}\]$/, '')
    .replace(/(\p{L})[-_](s|t|re|ve|ll|d|m)(?=[_\W]|$)/giu, "$1'$2")
    .replace(/[_-]+/g, ' ').replace(/^\s*NEW\s+/i, '').replace(/\s+/g, ' ').trim()
  return title || 'Untitled video'
}

function stageFor(status: Status) {
  if (status === 'uploading') return 'upload'
  if (status === 'queued' || status === 'running') return 'analysis'
  if (status === 'awaiting_choice') return 'pick'
  if (status === 'rendering' || status === 'done') return 'clips'
  return 'stopped'
}

function CopyLink({ id }: { id: string }) {
  const [message, setMessage] = useState('')
  async function copy() {
    const url = new URL('/job/' + id, location.origin).href
    try { await navigator.clipboard.writeText(url); setMessage('Copied ✓') }
    catch { window.prompt('Copy this link', url) }
    window.setTimeout(() => setMessage(''), 2000)
  }
  return <button className="compact-button" onClick={copy} aria-live="polite">{message || 'Copy link'}</button>
}

function JobView({ job, refresh, newJob, transferring, resume, uploadError }: {
  job: Detail; refresh: () => void; newJob: () => void; transferring: boolean
  resume: (file: File) => void; uploadError?: string
}) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState<'cancel' | 'remove' | null>(null)
  const live = ['uploading', 'queued', 'running', 'rendering'].includes(job.status)
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (job.expires_at == null) return
    setNow(Date.now())
    const timer = window.setInterval(() => setNow(Date.now()), 30_000)
    return () => window.clearInterval(timer)
  }, [job.expires_at])
  const seconds = (job.expires_at ?? 0) - now / 1000
  const remaining = seconds < 60 ? 'less than a minute' : `${Math.ceil(seconds / 60)} min`
  const retention = "Clips are kept for 1 hour after they're ready."
  const notice = job.expires_at == null ? retention
    : `⏳ These clips are deleted automatically in ${remaining} — download the ones you want.`
  const previous = useRef(job.status)
  const pct = job.status === 'uploading' && job.upload ? uploadPercent(job.upload) : job.progress[job.progress.length - 1]?.pct ?? 0
  useEffect(() => {
    const title = document.title
    document.title = job.status === 'done' ? '✅ Clips ready' : live ? `(${pct}%) ${statusLabel[job.status]}…` : statusLabel[job.status]
    if (job.status === 'done' && previous.current !== 'done') ding()
    previous.current = job.status
    return () => { document.title = title }
  }, [job.status, live, pct])
  const [output, setOutput] = useState<Output>(() => {
    const options = { ...job.options, ...job.render_options, ...job.pending_render_options }
    return { effects: options.effects ?? 'balanced', music: options.music ?? 'off', brand: options.brand ?? 'none',
      hook_style: options.hook_style ?? 'auto', quality: (options.quality === 'draft' ? 'draft' : 'hd'),
      format: options.format ?? 'vertical',
      style: options.style ?? 'bold', captions: options.captions ?? 'auto' }
  })
  const [remaking, setRemaking] = useState(false)
  async function advance(action: 'render' | 'retry' | 'more' | 'show-more', data?: MoreQuery | { clips: number[]; shown: number[] }) {
    if (action === 'render') { data = { ...data, ...output } as { clips: number[]; shown: number[] }; setRemaking(false) }
    setPending(true)
    setError('')
    try {
      await read(`/api/jobs/${job.id}/${action}`, { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
      refresh()
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not update this job.') }
    finally { setPending(false) }
  }
  async function upgradeClips(indices: number[], variant = '') {
    setPending(true)
    setError('')
    try {
      await read(`/api/jobs/${job.id}/upgrade`, { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ clips: indices, variant }) })
      refresh()
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not upgrade clips to HD.') }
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
  const stage = stageFor(job.status)
  const done = job.status === 'done' || (!live && job.status !== 'awaiting_choice' && job.clips.length > 0)
  const ratio: Record<string, string> = { vertical: '9:16', landscape: '16:9', square: '1:1' }
  const outputLabel = `${ratio[output.format] ?? output.format} · ${output.style} · ${languages.find(([v]) => v === output.captions)?.[1] ?? output.captions}`
  const madeIndices = [...new Set(job.clips.map(c => c.index))]
  const draftClips = job.clips.filter(c => c.quality === 'draft')
  const firstDraftVariant = draftClips[0]?.variant ?? ''
  const draftInFirstVariant = draftClips.filter(c => (c.variant ?? '') === firstDraftVariant).map(c => c.index)
  const reveal = (job.reserve_count ?? 0) > 0 && <button className="compact-button" disabled={pending} onClick={() => advance('show-more')}>Show more (free)</button>
  return <section className="job-view">
    <header className="job-header">
      <div className="job-title">
        <button className="compact-button" onClick={newJob}>← New job</button>
        <h1>{statusLabel[job.status]}<em>.</em></h1>
        <p className="job-name" title={displayTitle(job.name)}>{displayTitle(job.name)}</p>
        {done && <JobSummary job={job} />}
      </div>
      <div className="job-side">
        <div className="job-actions">{done && !remaking && <a className="primary small" href="#make-more">+ Make more clips</a>}
          {done && draftInFirstVariant.length > 0 && <button type="button" className="primary small" disabled={pending}
            onClick={() => upgradeClips(draftInFirstVariant, firstDraftVariant)}>↑ Upgrade {draftInFirstVariant.length === 1 ? 'clip' : `all ${draftInFirstVariant.length}`} to HD</button>}
          {done && job.clips.length > 0 && <a className="primary small" href={`/api/jobs/${job.id}/download.zip`} download>Download all (.zip)</a>}
          <CopyLink id={job.id} />{confirm ? <div className="confirm">
          <span>{confirm === 'cancel' ? 'Stop processing this video?' : 'Remove this job and its files?'}</span>
          <button disabled={pending} onClick={remove}>{confirm === 'cancel' ? 'Yes, cancel' : 'Yes, remove'}</button>
          <button onClick={() => setConfirm(null)}>Keep job</button></div> :
          <button className="compact-button" onClick={() => setConfirm(live ? 'cancel' : 'remove')}>{live ? 'Cancel job' : 'Remove'}</button>}
        </div>
        {done && job.notice && <p className="notice" role="status">{job.notice}</p>}
        {done && job.clips.length > 0 && job.expires_at != null && <p className="expiry-notice">{notice}</p>}
      </div>
    </header>
    {job.status === 'expired' ? <p>These clips expired and were deleted. Upload the video again to make new clips.</p> :
    <div className={done || stage === 'upload' ? undefined : 'job-grid'}>
      {!done && stage !== 'upload' && <aside className="job-rail" aria-label="Job progress and controls">
        <Timeline job={job}>
          <Notifications id={job.id} active={live || job.status === 'awaiting_choice'} />

        </Timeline>
      </aside>}
      <section className="job-stage" aria-label={statusLabel[job.status]} key={stage}>
        {(job.error || error) && <p className="notice" role="alert">{error || job.error}</p>}
        {stage === 'upload' && job.upload && <>
          <UploadProgress upload={job.upload} />
          {(uploadError || !transferring) && <label className="field-label">
            {uploadError && <span role="alert">{uploadError} </span>}Choose the same video to resume this upload.
            <input type="file" accept="video/*,.mkv,.webm,.mov" onChange={e => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (!file) return
              if (file.name !== job.name || file.size !== job.upload?.size || !originalFile(job.id, file)) {
                setError('Choose the original video for this job.')
                return
              }
              setError('')
              resume(file)
            }} />
          </label>}
        </>}
        {stage === 'analysis' && <Analysis job={job} />}
        {stage === 'pick' && <p>{retention}</p>}
        {stage === 'pick' && <Picker key={job.new_from ?? 0} job={job} busy={pending} output={outputLabel}
          quality={output.quality} setQuality={quality => setOutput(o => ({ ...o, quality }))}
          choose={(clips, shown) => advance('render', { clips, shown })}>{reveal}</Picker>}
        {done && remaking && <Picker only={madeIndices} job={job} busy={pending} output={outputLabel}
          quality={output.quality} setQuality={quality => setOutput(o => ({ ...o, quality }))}
          choose={(clips, shown) => advance('render', { clips, shown })}>
          <button className="compact-button" onClick={() => setRemaking(false)}>Back</button></Picker>}
        {stage === 'stopped' && job.status === 'interrupted' && <button className="primary" disabled={pending} onClick={() => advance('retry')}>Retry</button>}
        {(stage === 'clips' || stage === 'stopped') && !remaking && (job.clips.length > 0 || !done) && <Results job={job} notice={notice} refresh={refresh}
          busy={pending} onUpgrade={(indices, variant) => upgradeClips(indices, variant)} />}
        {done && !remaking && <MakeMore job={job} busy={pending} output={output} setOutput={setOutput}
          search={query => advance('more', { ...query, output })} remake={() => setRemaking(true)} />}
      </section>
    </div>}
  </section>
}

function selectedId() { return location.pathname.match(/^\/job\/([a-zA-Z0-9-]+)\/?$/)?.[1] ?? location.hash.match(/^#job\/([a-zA-Z0-9-]+)$/)?.[1] ?? '' }

export default function App() {
  const brandPage = location.pathname.replace(/\/$/, '') === '/brand'
  const [id, setId] = useState(selectedId)
  const [video, setVideo] = useState<Video | null>(null)
  const [allJobs, setAllJobs] = useState(false)
  const displayed = useRef<{ id: string; stage: string } | null>(null)
  const sessionJobs = useRef(new Set<string>())
  const [jobs, setJobs] = useState<Job[]>([])
  const [job, setJob] = useState<Detail | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const refresh = useCallback(() => setRevision(r => r + 1), [])
  const [transfers, setTransfers] = useState<Record<string, string>>({})
  async function sendFile(jobId: string, file: File) {
    setTransfers(previous => ({ ...previous, [jobId]: 'sending' }))
    try {
      await transfer(jobId, file)
      setTransfers(previous => {
        const next = { ...previous }
        delete next[jobId]
        return next
      })
      refresh()
    } catch (err) {
      setTransfers(previous => ({ ...previous, [jobId]: err instanceof Error ? err.message : 'Upload paused.' }))
    }
  }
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
    if (brandPage) return
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const init = { signal: controller.signal }
        const history = await read<Job[]>('/api/jobs', init)
        if (controller.signal.aborted) return
        setJobs(history)  // shared workspace: everyone sees every job (per-user accounts later)
        setLoaded(true)
        const exists = history.some(item => item.id === id)
        const detail = exists ? await read<Detail>(`/api/jobs/${id}`, init) : null
        if (!controller.signal.aborted) {
          const stage = detail && stageFor(detail.status)
          if (stage && displayed.current?.id === id && stage !== displayed.current.stage &&
            document.startViewTransition &&
            !matchMedia('(prefers-reduced-motion: reduce)').matches) {
            await document.startViewTransition(() => {
              if (!controller.signal.aborted) flushSync(() => setJob(detail))
            }).updateCallbackDone
          } else setJob(detail)
          if (controller.signal.aborted) return
          displayed.current = stage ? { id, stage } : null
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
  }, [id, revision, brandPage])

  return <><header className="topbar"><div className={id ? 'top-inner job-width' : 'top-inner'}>
    <a className="brand" href="/" aria-label="ClipForge home"><span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>ClipForge</a>
    <nav className="local"><a href="/brand" aria-current={brandPage ? 'page' : undefined}>Brand</a><i /> Local workspace</nav>
  </div></header>
    <main className={id ? 'workspace job-workspace' : 'workspace'}><div className="editor">
      {error && <p role="alert" className="notice">{error} <button onClick={refresh}>Retry</button>{id && <button onClick={() => navigate('')}>New job</button>}</p>}
      {brandPage ? <BrandPage /> : !id ? <Studio video={video} setVideo={setVideo} onCreated={(created, file) => {
        sessionJobs.current.add(created)
        try { localStorage.setItem('clipforge:job:' + created, '1') }
        catch { /* The direct link still works with storage disabled. */ }
        if (file) void sendFile(created, file)
        navigate(created)
      }} /> : job?.id === id ? <JobView key={id} job={job} refresh={refresh} transferring={transfers[id] === 'sending'}
          uploadError={transfers[id] === 'sending' ? undefined : transfers[id]} resume={file => void sendFile(id, file)} newJob={() => navigate('')} />
        : <p aria-live="polite">{error ? 'Job unavailable.' : 'Loading job…'}</p>}
    </div>{!id && !brandPage && <aside className="sidebar"><section className="history panel"><div className="panel-head"><h2>History</h2><span className="counter">{jobs.length}</span></div>
      {!jobs.length ? <div className="history-empty"><div className="film" aria-hidden="true"><i /></div>
        <strong>{loaded ? 'No jobs yet' : error ? 'History unavailable' : 'Loading history…'}</strong>
        {loaded && <p>Your videos and clips will appear here.</p>}</div> :
        <ul>{(allJobs ? jobs : jobs.slice(0, 6)).map(j => <li key={j.id} className={j.status === 'expired' ? 'expired' : undefined}><a href={`/job/${j.id}`} aria-current={j.id === id ? 'page' : undefined} onClick={e => {
          if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) { e.preventDefault(); navigate(j.id) }
        }}>
          <strong>{displayTitle(j.name)}</strong><span>{new Date(j.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} · {statusLabel[j.status]}{j.status === 'uploading' && j.upload && ` ${uploadPercent(j.upload)}%`}</span>
        </a></li>)}</ul>}
      {jobs.length > 6 && <button className="compact-button show-all" onClick={() => setAllJobs(!allJobs)}>{allJobs ? 'Show less' : `Show all ${jobs.length}`}</button>}
    </section><Library selected={video?.key ?? ''} onSelect={setVideo} /></aside>}</main></>
}
