import { useState } from 'react'

export type Status = 'queued' | 'running' | 'awaiting_choice' | 'rendering' | 'interrupted' | 'done' | 'error' | 'cancelled'
export type Job = { id: string; name: string; created_at: string; status: Status; error: string | null }
type Moment = { index: number; title: string; hook: string; score: number; reason: string }
type Candidate = Moment & { start: number; end: number; duration: number; sparkline?: number[] }
type EventLine = { stage: string; pct: number; message: string; at?: number; eta?: number; clip?: number; clip_pct?: number
  duration?: number; language?: string; mixed?: boolean; laugh_count?: number; snippet?: string; result?: unknown }
export type Detail = Job & {
  progress: EventLine[]
  suggested: { count: number; vibe: string; why: string } | null
  content?: string
  candidates: Candidate[]
  reserve_count?: number
  new_from?: number | null
  selected?: number[]
  queued_at?: number
  clips: (Moment & { url: string })[]
}

const stages = ['Download', 'Listen', 'Find moments', 'Pick', 'Edit', 'Render']
const stageIndex: Record<string, number> = { download: 0, transcribe: 1, select: 2, pick: 3, cut: 4, track: 4, render: 5 }
const funLines = ['Listening for the punchlines…', 'Counting audience laughs…', 'Following the story…']
const selectLines = ['Hunting for the perfect hook…', 'Weighing the payoffs…', 'Finding the lines worth replaying…']

function clock(seconds: number) {
  const total = Math.max(0, Math.floor(seconds))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

export function Timeline({ job }: { job: Detail }) {
  // Job details are polled while this view is open.
  const now = Date.now() / 1000
  const events = job.progress
  const last = events[events.length - 1]
  const active = job.status === 'running' || job.status === 'awaiting_choice'
    || (job.status === 'rendering' && job.queued_at === undefined)
  const current = active ? stageIndex[last?.stage ?? 'download'] : undefined
  const elapsed = stages.map(() => 0)
  const seen = new Set<number>()
  events.forEach((event, i) => {
    const stage = stageIndex[event.stage]
    if (stage === undefined) return
    seen.add(stage)
    const end = events[i + 1]?.at ?? (active ? now : event.at)
    if (event.at && end) elapsed[stage] += Math.max(0, end - event.at)
  })
  const sourceDuration = events.find(e => e.duration !== undefined)?.duration
  const language = events.find(e => e.language)
  const laughs = events.find(e => e.laugh_count !== undefined)?.laugh_count
  const snippets = events.filter(e => e.snippet).slice(-3)
  const count = job.selected?.length ?? job.suggested?.count
  const estimates = [undefined, sourceDuration && sourceDuration / 40, 150, undefined,
    count && 15 * count, count && 90 * count]
  const waiting = job.status === 'queued' || (job.status === 'rendering' && job.queued_at !== undefined)
  let message = last?.message ?? 'Starting analysis…'
  if (waiting) message = 'Waiting in queue'
  if (job.status === 'interrupted') message = 'Processing interrupted'
  if (job.status === 'cancelled') message = 'Job cancelled'
  const rotating = current === 1 ? funLines : current === 2 ? selectLines : null
  return <>
    <div className="progress-top"><strong>{message}</strong><span>{last?.pct ?? 0}%</span></div>
    <progress aria-label="Job progress" value={last?.pct ?? 0} max={100} />
    <ol className="steps">{stages.map((name, i) => {
      const done = seen.has(i) && (job.status === 'done' || (i < 4 && events.some(e =>
        stageIndex[e.stage] > i || (i === 3 && e.stage === 'queue'))) ||
        (i === 4 && job.selected?.[job.selected.length - 1] === last?.clip && current === 5))
      const isCurrent = current === i
      const estimate = estimates[i]
      let timing = estimate ? `≈ ${clock(estimate)}` : ''
      if (isCurrent || done || seen.has(i)) {
        timing = `${clock(elapsed[i])} elapsed`
        if (isCurrent && i === 0) timing += last?.eta !== undefined
          ? ` · ≈ ${clock(last.eta - (now - (last.at ?? now)))} left` : ' · preparing source'
        if (isCurrent && i === 3) timing += ' · your choice'
        if (isCurrent && estimate) timing += elapsed[i] < estimate
          ? ` · ≈ ${clock(estimate - elapsed[i])} left` : ' · finishing up'
      }
      return <li className={isCurrent ? 'current' : done ? 'complete' : ''} key={name} aria-current={isCurrent ? 'step' : undefined}>
        <span aria-hidden="true">{done ? '✓' : isCurrent ? '●' : '○'}</span><div>{name}<small>{timing}</small></div>
      </li>
    })}</ol>
    {rotating && <p className="fun-line">{rotating[Math.floor(elapsed[current!] / 5) % rotating.length]}</p>}
    {(current === 1 || current === 2) && snippets.length > 0 &&
      <blockquote className="snippets">{snippets.map((e, i) => <p key={i}>{e.snippet}</p>)}</blockquote>}
    {language && <p className="analysis-facts">{language.mixed ? 'Hindi / English' :
      new Intl.DisplayNames(['en'], { type: 'language' }).of(language.language!)}
      {laughs === 0 && ' · No live audience detected'}
      {laughs !== undefined && laughs > 0 && ` · ${laughs} likely audience reaction${laughs === 1 ? '' : 's'} (laughs or applause)`}</p>}
  </>
}

export function Picker({ job, busy, choose }: { job: Detail; busy: boolean; choose: (indices: number[]) => void }) {
  const available = job.candidates.filter(c => !job.clips.some(clip => clip.index === c.index))
  const firstNew = job.new_from ?? 1
  const moments = [...available.filter(c => c.index >= firstNew), ...available.filter(c => c.index < firstNew)]
  const recommended = Math.min(moments.length, job.suggested?.count ?? 1)
  const top = (n: number) => moments.slice(0, n).map(c => c.index)
  const [selected, setSelected] = useState(() => top(recommended))
  const [preview, setPreview] = useState<number | null>(null)
  const presets: [string, number][] = [
    ['Top 1', 1], ['Top 3', 3], [`AI pick (${recommended})`, recommended], ['All', moments.length],
  ]
  if (!moments.length) return null
  return <section className="picker">
    <header className="pick-banner">
      <h2>AI found {moments.length} {moments.length === 1 ? 'moment' : 'moments'} — recommends {recommended}</h2>
      <p>{job.suggested?.why}</p>
    </header>
    <div className="quick-picks">{presets.map(([label, n]) => <button key={label} disabled={busy} onClick={() => setSelected(top(n))}>{label}</button>)}</div>
    {moments.map(c => <article className="candidate" key={c.index}>
      <label><input type="checkbox" checked={selected.includes(c.index)} disabled={busy} onChange={e =>
        setSelected(e.target.checked ? [...selected, c.index] : selected.filter(i => i !== c.index))} />
        <span className="candidate-text"><strong>{c.hook}</strong><small>{c.title}</small></span>
        <span className="score">{c.score}/100</span></label>
      <p>{c.reason}</p>
      {c.sparkline && c.sparkline.length > 0 && <svg width="112" height="22" viewBox="0 0 112 22" role="img"
        aria-label={`Highlight intensity over this clip, peak ${Math.round(Math.max(...c.sparkline) * 100)}%`}>
        <title>Highlight intensity over time</title>
        <polyline fill="none" stroke="currentColor" strokeWidth="2" points={c.sparkline.map((v, i, points) =>
          `${1 + 110 * i / Math.max(1, points.length - 1)},${20 - 18 * v}`).join(' ')} />
      </svg>}
      <div className="moment-time"><span>{clock(c.start)}–{clock(c.end)} · {Math.round(c.duration)}s</span>
        <button className="text-button" aria-expanded={preview === c.index} onClick={() =>
          setPreview(preview === c.index ? null : c.index)}>{preview === c.index ? 'Close preview' : 'Preview ↗'}</button></div>
      {preview === c.index && <video controls playsInline autoPlay preload="metadata" aria-label={`Preview ${c.title}`}
        src={`/media/source/${job.id}#t=${c.start},${Math.min(c.end, c.start + 5)}`} />}
    </article>)}
    <div className="render-action"><button className="primary" disabled={busy || !selected.length}
      onClick={() => choose(selected)}>Render {selected.length} {selected.length === 1 ? 'clip' : 'clips'} →</button>
      <span>≈ {1.5 * selected.length} min</span></div>
  </section>
}

export function Results({ job }: { job: Detail }) {
  const rendering = job.status === 'rendering'
  const indices = [...new Set([...job.clips.map(c => c.index), ...(rendering ? job.selected ?? [] : [])])]
  return <>
    <h2>Clips <span className="counter">{job.clips.length}{rendering && ` / ${indices.length}`}</span></h2>
    {!indices.length && <p className="muted">No finished clips.</p>}
    <div className="clip-grid">{indices.map(index => {
      const clip = job.clips.find(c => c.index === index)
      if (clip) return <article className="clip-card" key={index}>
        <video src={clip.url} controls playsInline preload="metadata" aria-label={clip.title} />
        <div className="clip-info"><span className="score">{clip.score}/100</span><h3>{clip.hook}</h3>
          <p className="clip-title">{clip.title}</p><p>{clip.reason}</p><a href={clip.url} download>Download ↓</a></div></article>
      const event = [...job.progress].reverse().find(e => e.clip === index)
      const pct = event?.clip_pct ?? 0
      return <article className="clip-card" key={index}>
        <div className="skeleton"><span>{event?.stage === 'render' ? `Rendering · ${pct}%` : event ? 'Editing' : 'Waiting to render'}</span>
          <progress aria-label={`Render progress for clip ${index}`} value={pct} max={100} /></div>
        <div className="clip-info"><h3>{job.candidates.find(c => c.index === index)?.hook}</h3></div></article>
    })}</div>
  </>
}
