import { ClipEditor } from './ClipEditor'
import type { ReactNode } from 'react'
import { useLayoutEffect, useRef, useState } from 'react'

type Upload = { received: number; size: number }
export type Status = 'uploading' | 'upload_failed' | 'queued' | 'running' | 'awaiting_choice' | 'rendering' | 'interrupted' | 'done' | 'error' | 'cancelled' | 'expired'
export type Job = { id: string; name: string; created_at: string; status: Status; expires_at: number | null; upload?: Upload; error: string | null }
type Moment = { index: number; title: string; hook: string; score: number; reason: string }
type Candidate = Moment & { start: number; end: number; duration: number; sparkline?: number[] }
type EventLine = { stage: string; variant?: string; pct: number; message: string; at?: number; eta?: number; clip?: number; clip_pct?: number
  duration?: number; language?: string; mixed?: boolean; laugh_count?: number | null; content?: string; snippet?: string; result?: unknown }
type Editing = { effects: string; music: string; brand: string; hook_style?: string }
type RenderOptions = Partial<Editing & { format: string; style: string; captions: string; length: string; quality: 'draft' | 'hd'; fast: boolean }>
export type Detail = Job & {
  progress: EventLine[]
  suggested: { count: number; vibe: string; why: string } | null
  content?: string
  tuned?: boolean
  candidates: Candidate[]
  reserve_count?: number
  new_from?: number | null
  selected?: number[]
  active_edit?: string
  active_upgrade?: { variant: string; clips: number[] }
  queued_at?: number
  clips: (Moment & { url: string; version?: number; quality?: 'draft' | 'hd'; duration?: number; variant?: string; format?: string; editing?: Editing })[]
  options?: RenderOptions
  render_options?: RenderOptions
  pending_render_options?: RenderOptions
  notice?: string
}

const stages = ['Download', 'Listen', 'Find', 'Pick', 'Edit', 'Render']
const stageIndex: Record<string, number> = { download: 0, transcribe: 1, select: 2, pick: 3, cut: 4, track: 4, render: 5 }
const funLines = ['Listening for the punchlines…', 'Counting audience laughs…', 'Following the story…']
const selectLines = ['Hunting for the perfect hook…', 'Weighing the payoffs…', 'Finding the lines worth replaying…']

function formatDuration(seconds: number) {
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  if (minutes >= 60) return `${Math.floor(minutes / 60)}h ${minutes % 60}m`
  if (minutes) return `${minutes}m ${total % 60}s`
  return `${total}s`
}

function elapsedTime(job: Detail, end?: number) {
  const created = Date.parse(job.created_at) / 1000
  const started = Number.isFinite(created) ? created : job.progress[0]?.at ?? end ?? 0
  return (end ?? started) - started
}

function sourceLanguage(event?: EventLine) {
  if (!event?.language) return undefined
  if (event.mixed) return 'Hindi / English'
  try { return new Intl.DisplayNames(['en'], { type: 'language' }).of(event.language) }
  catch { return event.language }
}

function reactionCount(events: EventLine[]) {
  const count = events.find(e => e.laugh_count != null)?.laugh_count
  const duration = events.find(e => e.duration != null)?.duration
  return count != null && duration != null && count * 20 <= duration ? count : undefined
}

export function JobSummary({ job }: { job: Detail }) {
  const end = job.progress[job.progress.length - 1]?.at
  const language = sourceLanguage(job.progress.find(e => e.language))
  const reactions = reactionCount(job.progress)
  const facts = [
    `${job.clips.length} ${job.clips.length === 1 ? 'clip' : 'clips'}`,
    end != null && formatDuration(elapsedTime(job, end)), language,
    reactions != null && `${reactions} ${reactions === 1 ? 'reaction' : 'reactions'}`,
  ]
  return <p className="summary-facts" aria-label="Job summary">{facts.filter(Boolean).join(' · ')}</p>
}

function waiting(job: Detail) {
  return job.status === 'queued' || (job.status === 'rendering' && job.queued_at !== undefined)
}

function ProgressBar({ value, label, moving }: { value: number; label: string; moving: boolean }) {
  return <div className={`progress-track ${moving ? 'moving' : ''}`} role="progressbar" aria-label={label}
    aria-valuemin={0} aria-valuemax={100} aria-valuenow={value}>
    <span style={{ width: `${value}%` }} />
  </div>
}

function bytes(n: number) {
  const [unit, factor] = n >= 1e9 ? ['GB', 1e9] as const : n >= 1e6 ? ['MB', 1e6] as const : ['KB', 1e3] as const
  return `${Number((n / factor).toFixed(1))} ${unit}`
}

export function uploadPercent(upload: Upload) {
  return Math.floor(upload.received * 100 / upload.size)
}

export function UploadProgress({ upload }: { upload: Upload }) {
  const [start] = useState(() => ({ bytes: upload.received, at: performance.now() }))
  const rate = (upload.received - start.bytes) * 1000 / Math.max(1, performance.now() - start.at)
  const seconds = (upload.size - upload.received) / rate
  const eta = seconds >= 60 ? `${Math.ceil(seconds / 60)} min` : `${Math.ceil(seconds)} sec`
  const pct = uploadPercent(upload)
  return <section className="analysis-stage">
    <h2>Uploading {pct}%</h2>
    <ProgressBar value={pct} label="Video upload" moving={rate > 0} />
    <p role="status">{bytes(upload.received)} / {bytes(upload.size)} · {rate > 0 ? `${bytes(rate)}/s · ${eta} left` : 'Estimating speed…'}</p>
    <p>Keep this tab open until upload finishes.</p>
  </section>
}

export function Timeline({ job, children }: { job: Detail; children: ReactNode }) {
  const [expanded, setExpanded] = useState(false)
  const events = job.progress
  const last = events[events.length - 1]
  const now = Date.now() / 1000
  const inQueue = waiting(job)
  const active = !inQueue && ['running', 'awaiting_choice', 'rendering'].includes(job.status)
  const current = !active ? undefined : job.status === 'awaiting_choice' ? 3
    : stageIndex[last?.stage ?? 'download']
  const elapsed = stages.map(() => 0)
  const seen = new Set<number>()
  events.forEach((event, i) => {
    const stage = stageIndex[event.stage]
    if (stage === undefined) return
    seen.add(stage)
    const end = events[i + 1]?.at ?? (active ? now : event.at)
    if (event.at && end) elapsed[stage] += Math.max(0, end - event.at)
  })
  const duration = events.find(e => e.duration !== undefined)?.duration
  const language = events.find(e => e.language)
  const laughs = reactionCount(events)
  const content = job.content ?? events.find(e => e.content)?.content
  const count = job.selected?.length ?? job.suggested?.count
  const isDraft = !job.active_upgrade && (job.render_options?.quality ?? job.options?.quality) === 'draft'
  const selectEst = job.options?.fast ? 28 : 55
  const renderPerClip = isDraft ? 5 : 16
  const estimates = [undefined, duration && duration / 40, selectEst, undefined, count && 3 * count, count && renderPerClip * count]
  const pct = job.status === 'done' ? 100 : last?.pct ?? 0
  const estimate = current === undefined ? undefined : estimates[current]
  let eta = '—'
  if (inQueue) eta = 'In queue'
  else if (current === 3) eta = 'Your choice'
  else if (current === 0 && last?.eta != null) eta = `≈ ${formatDuration(last.eta - (now - (last.at ?? now)))}`
  else if (current !== undefined && estimate) eta = elapsed[current] >= estimate ? 'Finishing up' : `≈ ${formatDuration(estimate - elapsed[current])}`
  else if (active) eta = 'Estimating…'
  const total = elapsedTime(job, active || inQueue ? now : last?.at)
  return <>
    <ol className="steps" aria-label="Job steps">{stages.map((name, i) => {
      const isCurrent = current === i
      const done = seen.has(i) && !isCurrent && (job.status === 'done' ||
        (current !== undefined ? i < current : events.some(e => stageIndex[e.stage] > i || (i === 3 && e.stage === 'queue'))))
      const stageEstimate = estimates[i]
      const timing = seen.has(i) ? formatDuration(elapsed[i]) : stageEstimate ? `≈ ${formatDuration(stageEstimate)}` : ''
      return <li className={isCurrent ? 'current' : done ? 'complete' : ''} key={name} aria-current={isCurrent ? 'step' : undefined}>
        <span className="step-mark" aria-hidden="true">{done && <svg viewBox="0 0 16 16"><path d="m3 8 3.3 3.3L13 4.7" /></svg>}</span>
        <span>{name}<span className="sr-only">{done ? ', complete' : isCurrent ? ', active' : ', pending'}</span></span>
        <small>{timing}</small>
      </li>
    })}</ol>
    <button className="rail-toggle compact-button" aria-expanded={expanded} aria-controls="job-details"
      onClick={() => setExpanded(!expanded)}>{pct}% · {expanded ? 'Hide details' : 'Job details'}</button>
    <div id="job-details" className={`rail-details ${expanded ? 'expanded' : ''}`}>
      <div className="progress-top"><strong>Overall progress</strong><b>{pct}%</b></div>
      <ProgressBar value={pct} label="Overall progress" moving={active && current !== 3} />
      <dl className="job-timing"><div><dt>Elapsed</dt><dd>{Number.isFinite(total) ? formatDuration(total) : '—'}</dd></div>
        <div><dt>Step ETA</dt><dd>{eta}</dd></div></dl>
      {(language || laughs != null || content && content !== 'auto') && <ul className="analysis-facts" aria-label="Source details">
        {language?.language && <li>{sourceLanguage(language)}</li>}
        {laughs != null && <li>{laughs ? `${laughs} likely audience reaction${laughs === 1 ? '' : 's'}` : 'No live audience detected'}</li>}
        {content && content !== 'auto' && <li>{content === 'gaming' ? 'Gaming' : 'Talk / Podcast'}</li>}
      </ul>}
      {children}
    </div>
  </>
}

export function Analysis({ job }: { job: Detail }) {
  const events = job.progress
  const last = events[events.length - 1]
  const queued = waiting(job)
  const stage = last?.stage
  const rotating = stage === 'transcribe' ? funLines : stage === 'select' ? selectLines : []
  const start = events.find(e => e.stage === stage)?.at
  const tick = start ? Math.max(0, Math.floor((Date.now() / 1000 - start) / 5)) : 0
  const snippets = events.filter(e => e.snippet)
  return <section className="analysis-stage">
    <div className="analysis-status">
      <h2 role="status" key={queued ? 'queue' : last?.message}>{queued ? 'Waiting in queue' : last?.message ?? 'Starting analysis…'}</h2>
      {!queued && rotating.length > 0 && <p key={rotating[tick % rotating.length]}>{rotating[tick % rotating.length]}</p>}
    </div>
    <section className="transcript"><h3>Live transcript</h3>
      {snippets.length ? <ol role="log" aria-label="Live transcript">{snippets.slice(-5).map((e, i, recent) =>
        <li key={snippets.length - recent.length + i} style={{ opacity: 1 - .09 * (recent.length - 1 - i) }}>{e.snippet}</li>)}</ol>
        : <p className="muted">Transcript lines will appear here as the video is analyzed.</p>}
    </section>
  </section>
}

type Preview = Moment & { url: string; version?: number; quality?: 'draft' | 'hd'; variant?: string; duration?: number; start?: number; end?: number; sparkline?: number[] }

function mediaSrc(clip: Preview) {
  const base = clip.version ? `${clip.url}?v=${clip.version}` : clip.url
  return clip.start == null ? base : `${base}#t=${clip.start},${clip.end}`
}

function Poster({ clip, jobId, midpoint, open, children, download, onUpgrade, busy }: {
  clip: Preview; jobId: string; midpoint?: number; open: () => void; children?: ReactNode; download?: string
  onUpgrade?: () => void; busy?: boolean
}) {
  const [missingPoster, setMissingPoster] = useState(false)
  const [hover, setHover] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [measured, setMeasured] = useState<number>()
  const duration = measured ?? clip.duration
  const label = duration != null && Number.isFinite(duration) ? formatDuration(duration) : undefined
  const isDraft = clip.quality === 'draft'
  const src = mediaSrc(clip)
  function stop() {
    setHover(false)
    setPlaying(false)
  }
  return <article className="clip-card">
    <div className="poster" onPointerEnter={e => setHover(e.pointerType === 'mouse')} onPointerLeave={stop}>
      <button className="play-poster" aria-label={`Play ${clip.hook || clip.title}`} onClick={() => { stop(); open() }}>
        {missingPoster && midpoint != null
          ? <video muted playsInline preload="metadata" src={`/media/source/${jobId}#t=${midpoint}`} />
          : <img loading="lazy" src={clip.variant?.match(/-edit\d+$/) ? `${clip.url.slice(0, clip.url.lastIndexOf('/'))}/${String(clip.index).padStart(2, '0')}.poster.jpg` : `/media/${jobId}/${clip.index}.poster.jpg`} alt="" onError={() => setMissingPoster(true)} />}
        {(hover || download && !clip.duration && measured == null) && <video muted playsInline autoPlay={hover} preload="metadata"
          style={{ opacity: playing ? 1 : 0 }} onPlaying={() => setPlaying(true)}
          onLoadedMetadata={e => { if (download) setMeasured(e.currentTarget.duration) }}
          src={src} />}
      </button>
      {download && clip.quality && <span className={`quality-badge ${isDraft ? 'draft' : 'hd'}`}>{isDraft ? 'Preview 540p' : 'HD 1080p'}</span>}
      {label && <span className="duration">{label}</span>}
      {download && <a className="poster-action" href={src} download title={download} aria-label={`Download ${clip.hook || clip.title}`}>↓</a>}
      {children}
    </div>
    <div className="clip-info">
      <h3>{clip.hook || clip.title}</h3>
      <div className="clip-meta-row">
        <p>Score {clip.score}{label && ` · ${label}`}</p>
        {isDraft && onUpgrade && <button type="button" className="upgrade-chip" disabled={busy} onClick={onUpgrade}>↑ HD</button>}
      </div>
    </div>
  </article>
}

function Lightbox({ clips, index, select, close, editJob, saved, onUpgrade, busy }: {
  clips: Preview[]; index: number; select: (index: number) => void; close: () => void; editJob?: string; saved?: () => void
  onUpgrade?: (clip: Preview) => void; busy?: boolean
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [editing, setEditing] = useState(false)
  const clip = clips[index]
  useLayoutEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])
  const move = (step: number) => select((index + step + clips.length) % clips.length)
  const src = mediaSrc(clip)
  return <dialog ref={dialog} className={editing ? 'lightbox editing' : 'lightbox'} aria-labelledby="preview-title" onCancel={close}
    onClick={e => { if (e.target === dialog.current) close() }}
    onKeyDown={e => {
      if (!editing && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
        e.preventDefault()
        move(e.key === 'ArrowLeft' ? -1 : 1)
      }
    }}>
    {editing && editJob ? <ClipEditor jobId={editJob} index={clip.index} variant={clip.variant ?? ''}
      back={() => setEditing(false)} saved={() => { close(); saved?.() }} /> :
    <div className="lightbox-content"><div className="lightbox-actions">
      {clip.quality === 'draft' && onUpgrade && <button className="upgrade-btn" disabled={busy} onClick={() => { close(); onUpgrade(clip) }}>↑ Upgrade to 1080p HD</button>}
      {editJob && <button onClick={() => setEditing(true)}>Edit</button>}
      <button aria-label="Previous clip" disabled={clips.length < 2} onClick={() => move(-1)}>←</button>
      <button aria-label="Next clip" disabled={clips.length < 2} onClick={() => move(1)}>→</button>
      <button onClick={close} autoFocus>Close</button></div>
      <video key={src + clip.index} src={src}
        controls autoPlay playsInline aria-label={clip.hook} />
      <h3 id="preview-title">{clip.hook || clip.title}</h3><p>{clip.reason}</p>
      {clip.start != null && clip.end != null && <small>{formatDuration(clip.start)} – {formatDuration(clip.end)}</small>}
      {!!clip.sparkline?.length && <svg width="112" height="22" viewBox="0 0 112 22" role="img"
        aria-label={`Highlight intensity, peak ${Math.round(Math.max(...clip.sparkline) * 100)}%`}>
        <polyline fill="none" stroke="currentColor" strokeWidth="2" points={clip.sparkline.map((value, i, points) =>
          `${1 + 110 * i / Math.max(1, points.length - 1)},${20 - 18 * value}`).join(' ')} />
      </svg>}
    </div>}
  </dialog>
}

export function Picker({ job, busy, choose, children, only, output, quality, setQuality }: {
  children?: ReactNode; job: Detail; busy: boolean; choose: (indices: number[], shown: number[]) => void; only?: number[]
  output?: string; quality?: 'draft' | 'hd'; setQuality?: (q: 'draft' | 'hd') => void
}) {
  const available = only ? job.candidates.filter(c => only.includes(c.index)) : job.candidates.filter(c => !job.clips.some(clip => clip.index === c.index))
  const firstNew = job.new_from ?? 1
  const moments = [...available.filter(c => c.index >= firstNew), ...available.filter(c => c.index < firstNew)]
  const previews = moments.map(c => ({ ...c, url: `/media/source/${job.id}` }))
  const recommended = only ? moments.length : Math.min(moments.length, job.suggested?.count ?? 1)
  const top = (n: number) => moments.slice(0, n).map(c => c.index)
  const [selected, setSelected] = useState(() => top(recommended))
  const [preview, setPreview] = useState<number | null>(null)
  const current = previews.findIndex(c => c.index === preview)
  const presets: [string, number][] = [
    ['Top 1', 1], ['Top 3', 3], [`AI pick (${recommended})`, recommended], ['All', moments.length],
  ]
  const secPerClip = quality === 'draft' ? 5 : 16
  if (!moments.length) return <p>All available moments have been rendered.</p>
  return <section className="picker">
    <header className="pick-banner">
      <h2>{only ? `Re-make ${moments.length} ${moments.length === 1 ? 'clip' : 'clips'} as ${output}` : `AI found ${moments.length} ${moments.length === 1 ? 'moment' : 'moments'} — recommends ${recommended}`}</h2>
      {job.tuned && <ul className="analysis-facts"><li>Tuned to your picks</li></ul>}
      <p>{only ? 'Untick any you don’t need.' : job.suggested?.why}</p>
    </header>
    <div className="section-heading"><div className="quick-picks">{presets.map(([label, n]) => <button key={label} disabled={busy} onClick={() => setSelected(top(n))}>{label}</button>)}</div>{children}</div>
    <div className="candidate-grid">{previews.map(c => <Poster jobId={job.id} key={c.index} clip={c} midpoint={(c.start + c.end) / 2} open={() => setPreview(c.index)}>
      <input className="poster-check" type="checkbox" aria-label={`Select ${c.hook}`} checked={selected.includes(c.index)} disabled={busy}
        onChange={e => setSelected(e.target.checked ? [...selected, c.index] : selected.filter(i => i !== c.index))} />
    </Poster>)}</div>
    {current >= 0 && <Lightbox clips={previews} index={current}
      select={i => setPreview(previews[i].index)} close={() => setPreview(null)} />}
    <div className="render-action">
      <button className="primary" disabled={busy || !selected.length}
        onClick={() => choose(selected, moments.map(c => c.index))}>
        {quality === 'draft' ? `Preview ${selected.length}` : `Make ${selected.length}`} {selected.length === 1 ? 'clip' : 'clips'} →
      </button>
      {setQuality && <div className="quality-toggle" role="radiogroup" aria-label="Render quality">
        <button type="button" className={quality === 'draft' ? 'chosen' : ''} disabled={busy} onClick={() => setQuality('draft')}>Preview 540p</button>
        <button type="button" className={quality !== 'draft' ? 'chosen' : ''} disabled={busy} onClick={() => setQuality('hd')}>Full HD 1080p</button>
      </div>}
      <span>{output && <>{output} · </>}≈ {formatDuration(Math.max(4, Math.ceil(secPerClip * selected.length / (selected.length > 1 ? 1.8 : 1))))}</span>
    </div>
  </section>
}

export function Results({ job, notice, refresh, onUpgrade, busy }: {
  job: Detail; notice: string; refresh: () => void; onUpgrade?: (indices: number[], variant: string) => void; busy?: boolean
}) {
  const [preview, setPreview] = useState<string | null>(null)
  const ratio: Record<string, string> = { vertical: 'Vertical 9:16', landscape: 'Landscape 16:9', square: 'Square 1:1' }
  const lang: Record<string, string> = { roman: 'Auto language', english: 'English', native: 'Native script', auto: 'Auto language' }
  const clips = [...job.clips].sort((a, b) => (a.variant ?? '').localeCompare(b.variant ?? '') || a.index - b.index)
  const groups = [...new Set(clips.map(c => c.variant ?? ''))]
  const styleLabels: Record<string, string> = { bold: 'Viral Bold', clean: 'Editorial', pill: 'Soft Pill', kinetic: 'Kinetic', neon: 'Neon' }
  const label = (variant: string) => {
    const [format, style, captions] = variant ? variant.split('-') : [job.options?.format ?? 'vertical', job.options?.style ?? 'bold', job.options?.captions ?? 'roman']
    const editing = clips.find(c => (c.variant ?? '') === variant)?.editing
    const version = variant.match(/-edit(\d+)$/)?.[1]
    return [version && `Edit ${version}`, ratio[format ?? ''] ?? format, style && (styleLabels[style] ?? style[0].toUpperCase() + style.slice(1)), lang[captions ?? ''] ?? captions, editing?.brand, editing?.effects, editing && (editing.music === 'off' ? 'Clean audio' : `Music ${editing.music}`)].filter(Boolean).join(' · ')
  }
  const editNumber = job.active_edit?.match(/-edit(\d+)$/)?.[1]
  const current = clips.findIndex(c => c.url === preview)
  const rendering = job.status === 'rendering'
  const canModify = ['done', 'cancelled', 'error'].includes(job.status)
  const latest = (index: number) => [...job.progress].reverse()
    .find(e => e.clip === index && (!job.active_edit || e.variant === job.active_edit))
  const pending = rendering ? (job.selected ?? []).filter(i => job.active_upgrade ? true : !latest(i)?.result) : []
  const card = (clip: Detail['clips'][number]) => {
    const candidate = job.candidates.find(c => c.index === clip.index)
    return <Poster jobId={job.id} key={clip.url + (clip.version ?? '')} clip={{ ...clip, duration: clip.duration ?? candidate?.duration }}
      midpoint={candidate && (candidate.start + candidate.end) / 2} open={() => setPreview(clip.url)} download={notice}
      busy={busy} onUpgrade={canModify && onUpgrade ? () => onUpgrade([clip.index], clip.variant ?? '') : undefined} />
  }
  return <section className="results">
    <div className="section-heading"><h2>Clips <span className="counter">{job.clips.length}{pending.length > 0 && ` + ${pending.length} ${job.active_upgrade ? 'upgrading' : 'in progress'}`}</span></h2></div>
    {!clips.length && !pending.length && <p className="muted">{job.status === 'done' ? job.progress[job.progress.length - 1]?.message ?? 'No finished clips.' : 'No finished clips.'}</p>}
    {groups.map(variant => <div className="clip-group" key={variant || 'original'}>
      {groups.length > 1 && <h3 className="group-title">{label(variant)}</h3>}
      <div className="clip-grid">{clips.filter(c => (c.variant ?? '') === variant).map(card)}</div>
    </div>)}
    {pending.length > 0 && <div className="clip-group"><h3 className="group-title">{job.active_upgrade ? 'Upgrading to 1080p HD' : 'In progress'}</h3><div className="clip-grid">{pending.map(index => {
      const candidate = job.candidates.find(c => c.index === index)
      const event = latest(index)
      const pct = event?.clip_pct ?? 0
      return <article className="clip-card" key={`pending-${index}`}>
        <div className="skeleton"><span>{event?.stage === 'render' ? `${job.active_upgrade ? 'Upgrading HD' : 'Rendering'} · ${pct}%` : event ? 'Editing' : 'Waiting to render'}</span>
          <ProgressBar label={`Render progress for clip ${index}`} value={pct} moving={event?.stage === 'render'} /></div>
        <div className="clip-info"><h3>{candidate?.hook || candidate?.title || `Clip ${index}`}</h3>{editNumber && <p>Edit {editNumber}</p>}</div></article>
    })}</div></div>}
    {current >= 0 && <Lightbox clips={clips} index={current} saved={refresh} busy={busy}
      editJob={canModify ? job.id : undefined}
      onUpgrade={canModify && onUpgrade ? clip => onUpgrade([clip.index], clip.variant ?? '') : undefined}
      select={i => setPreview(clips[i]?.url ?? null)} close={() => setPreview(null)} />}
  </section>
}
