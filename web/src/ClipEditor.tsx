import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'

type Word = { i: number; start: number; end: number; text: string; hidden: boolean }
type Options = {
  captions: boolean; music: boolean; effects: 'calm' | 'balanced' | 'hype'
  style?: 'bold' | 'clean' | 'pill' | 'kinetic' | 'neon'
  hook_style?: 'auto' | 'editorial' | 'glass' | 'pill' | 'off'
}
type Draft = { start: number; end: number; originalStart: number; originalEnd: number; min: number; max: number
  hook: string; words: Word[]; options: Options }
type Edge = 'start' | 'end'

function time(seconds: number) {
  const tenths = Math.round(seconds * 10)
  return `${Math.floor(tenths / 600)}:${((tenths % 600) / 10).toFixed(1).padStart(4, '0')}`
}

async function responseError(response: Response) {
  const body = await response.json().catch(() => ({}))
  return new Error(typeof body.detail === 'string' ? body.detail : 'Could not apply this edit.')
}

export function ClipEditor({ jobId, index, variant, saved, back }: {
  jobId: string; index: number; variant: string; saved: () => void; back: () => void
}) {
  const endpoint = `/api/jobs/${jobId}/clips/${index}/edit?variant=${encodeURIComponent(variant)}`
  const [initial, setInitial] = useState<Draft>()
  const [draft, setDraft] = useState<Draft>()
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const panel = useRef<HTMLElement>(null)
  const video = useRef<HTMLVideoElement>(null)
  const [playhead, setPlayhead] = useState(0)
  const [playing, setPlaying] = useState(false)
  useEffect(() => {
    panel.current?.focus()
    const controller = new AbortController()
    async function load() {
      const response = await fetch(endpoint, { signal: controller.signal })
      if (!response.ok) throw await responseError(response)
      const data: Draft = await response.json()
      if (!controller.signal.aborted) {
        setDraft(data)
        setInitial(data)
        setPlayhead(data.start)
      }
    }
    load().catch(err => { if (!controller.signal.aborted) setError(err.message) })
    return () => controller.abort()
  }, [endpoint])

  function seek(seconds: number) {
    if (video.current) {
      video.current.currentTime = seconds
      setPlayhead(seconds)
    }
  }
  function toggle() {
    const player = video.current
    if (!player || !draft) return
    if (!player.paused) player.pause()
    else {
      if (player.currentTime < draft.start || player.currentTime >= draft.end - .015) seek(draft.start)
      player.play().catch(() => setError('Could not play this source video.'))
    }
  }
  function trim(edge: Edge, value: number, snap: boolean) {
    if (!draft) return
    const low = edge === 'start' ? draft.min : Math.max(draft.originalEnd - 15, draft.start + 1 / 30)
    const high = edge === 'end' ? draft.max : Math.min(draft.originalStart + 15, draft.end - 1 / 30)
    let point = Math.max(low, Math.min(high, value))
    if (snap) {
      const boundaries = [draft.originalStart, draft.originalEnd, low, high, ...draft.words.map(w => w[edge])]
      const nearest = boundaries.filter(t => t >= low && t <= high)
        .reduce((best, t) => Math.abs(point - t) < Math.abs(point - best) ? t : best, low)
      // A silent section still allows free trimming.
      if (Math.abs(nearest - point) <= .5) point = nearest
    }
    video.current?.pause()
    setDraft({ ...draft, [edge]: point })
    seek(point)
  }
  function keys(event: KeyboardEvent) {
    if (!draft || event.altKey || event.ctrlKey || event.metaKey) return
    const target = event.target as HTMLElement
    const edge = target.dataset.edge as Edge | undefined
    if (target.matches('input:not([type="range"]), textarea, select')) return
    if (event.key === ' ' && !target.closest('button')) {
      event.preventDefault()
      toggle()
    } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault()
      const delta = event.key === 'ArrowLeft' ? -.1 : .1
      if (edge) trim(edge, draft[edge] + delta, false)
      else {
        video.current?.pause()
        seek(Math.max(draft.start, Math.min(draft.end, (video.current?.currentTime ?? draft.start) + delta)))
      }
    }
  }
  function changeWord(id: number, change: Partial<Pick<Word, 'text' | 'hidden'>>) {
    setDraft(current => current && { ...current, words: current.words.map(w => w.i === id ? { ...w, ...change } : w) })
  }
  async function save() {
    if (!draft || !initial || saving) return
    setError('')
    setSaving(true)
    const words = draft.words.filter((w, n) => w.text !== initial.words[n].text || w.hidden !== initial.words[n].hidden)
      .map(({ i, text, hidden }) => ({ i, text, hidden: hidden || !text.trim() }))
    try {
      const { start, end, hook, options } = draft
      const response = await fetch(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ start, end, hook, words, options }) })
      if (!response.ok) throw await responseError(response)
      saved()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the edit.')
      setSaving(false)
    }
  }
  const words = draft?.words.filter(w => w.start < draft.end && w.end > draft.start) ?? []
  const percent = (t: number) => draft ? (t - draft.min) * 100 / (draft.max - draft.min) : 0
  return <section ref={panel} tabIndex={-1} className="clip-editor lightbox-content" onKeyDown={keys}>
    <header><h2 id="preview-title">Edit clip {index}</h2><button className="compact-button" onClick={back} disabled={saving}>Back</button></header>
    {error && <p role="alert" className="notice">{error}</p>}
    {!draft && !error && <p role="status">Loading transcript…</p>}
    {draft && <>
      <video ref={video} src={`/media/source/${jobId}`} playsInline preload="auto" tabIndex={0}
        aria-label="Source trim preview" onClick={toggle} onLoadedMetadata={() => seek(draft.start)}
        onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
        onError={() => setError('The source video could not be previewed.')}
        onTimeUpdate={e => {
          const player = e.currentTarget
          if (!player.paused && player.currentTime >= draft.end) { player.pause(); seek(draft.end) }
          else setPlayhead(player.currentTime)
        }} />
      <div className="trim-readout"><button className="compact-button" onClick={toggle}>{playing ? 'Pause' : 'Play'}</button>
        <span>{time(playhead)}</span><small>Space to play · ← → nudge 0.1s</small></div>
      <fieldset className="trim"><legend>Trim <span>{time(draft.start)} – {time(draft.end)}</span></legend>
        <div className="trim-track">
          <div className="trim-selection" style={{ left: percent(draft.start) + '%', right: (100 - percent(draft.end)) + '%' }} />
          <input className="source-scrub" type="range" aria-label="Preview playhead"
            min={draft.min} max={draft.max} step="0.1" value={playhead}
            onChange={e => seek(Math.max(draft.start, Math.min(draft.end, Number(e.target.value))))} />
          {(['start', 'end'] as const).map(edge => <input key={edge} type="range" aria-label={`Trim ${edge}`}
            data-edge={edge} min={draft.min} max={draft.max} step="any" value={draft[edge]} aria-valuetext={time(draft[edge])}
            onChange={e => trim(edge, Number(e.target.value), true)} />)}
        </div>
      </fieldset>
      <label className="brand-field">Hook text<input className="instructions" maxLength={500}
        value={draft.hook} onChange={e => setDraft({ ...draft, hook: e.target.value })} /></label>
      <div className="editor-options">
        {(['captions', 'music'] as const).map(key => <label key={key}><input type="checkbox" checked={draft.options[key]}
          onChange={e => setDraft({ ...draft, options: { ...draft.options, [key]: e.target.checked } })} />
          {key === 'music' ? 'Music' : 'Captions'}</label>)}
        <label>Style <select value={draft.options.style ?? 'bold'} onChange={e => setDraft({ ...draft,
          options: { ...draft.options, style: e.target.value as Options['style'] } })}>
          <option value="bold">Viral Bold</option><option value="clean">Editorial</option>
          <option value="pill">Soft Pill</option><option value="kinetic">Kinetic</option><option value="neon">Neon</option>
        </select></label>
        <label>Hook <select value={draft.options.hook_style ?? 'auto'} onChange={e => setDraft({ ...draft,
          options: { ...draft.options, hook_style: e.target.value as Options['hook_style'] } })}>
          <option value="auto">Auto</option><option value="editorial">Editorial</option>
          <option value="glass">Glass</option><option value="pill">Pill</option><option value="off">Off</option>
        </select></label>
        <label>Effects <select value={draft.options.effects} onChange={e => setDraft({ ...draft,
          options: { ...draft.options, effects: e.target.value as Options['effects'] } })}>
          <option value="calm">Calm</option><option value="balanced">Balanced</option><option value="hype">Hype</option>
        </select></label>
      </div>
      <fieldset><legend>Transcript</legend>
        {words.length ? <ol className="edit-words">{words.map(w => <li key={w.i}>
          <button className="word-time" aria-label={`Seek to ${time(w.start)}`} onClick={() => seek(Math.max(draft.start, w.start))}>{time(w.start)}</button>
          <input aria-label={`Caption at ${time(w.start)}`} className={w.hidden ? 'hidden-word' : ''} value={w.text}
            maxLength={250} onChange={e => changeWord(w.i, { text: e.target.value, hidden: !e.target.value.trim() })} />
          <button aria-label={`${w.hidden ? 'Restore' : 'Hide'} word at ${time(w.start)}`} onClick={() =>
              changeWord(w.i, { hidden: !w.hidden, text: w.text.trim() ? w.text : initial?.words.find(word => word.i === w.i)?.text || '' })}>{w.hidden ? 'Restore' : 'Hide'}</button>
        </li>)}</ol> : <p>No words in this selection.</p>}
      </fieldset>
      <button className="primary" disabled={saving} onClick={save}>{saving ? 'Saving…' : 'Save & re-render'}</button>
    </>}
  </section>
}
