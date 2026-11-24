import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'

type Template = { name: string; font: string; primary: string; accent: string; handle: string; logo: string | null }
type Catalog = { default: string; templates: Record<string, Template> }
const blank: Template = { name: '', font: 'Montserrat', primary: '#ffffff', accent: '#ffce32', handle: '', logo: null }

function useBrands() {
  const [catalog, setCatalog] = useState<Catalog>({ default: 'none', templates: {} })
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    fetch(window.location.origin + '/api/brands', { signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error()
      setCatalog(await response.json())
    }).catch(() => { if (!controller.signal.aborted) setError('Could not load brand templates.') })
    return () => controller.abort()
  }, [])
  return { catalog, setCatalog, error }
}

export function BrandSelect({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const { catalog, error } = useBrands()
  return <label className="brand-field">Brand
    <select value={value === 'default' ? catalog.default : value} onChange={e => onChange(e.target.value)}>
      <option value="none">ClipForge{catalog.default === 'none' ? ' (default)' : ''}</option>
      {Object.entries(catalog.templates).map(([id, b]) => <option key={id} value={id}>{b.name}{catalog.default === id ? ' (default)' : ''}</option>)}
    </select>{error && <small role="alert">{error}</small>}
  </label>
}

// Decode SVG in an image context, then send a bounded bitmap to the local renderer.
async function logoPng(file: File): Promise<Blob> {
  if (!/\.(png|svg)$/i.test(file.name)) throw new Error('Choose a PNG or SVG logo.')
  const image = new Image()
  const url = URL.createObjectURL(file)
  try {
    image.src = url
    await image.decode()
    const w = image.naturalWidth, h = image.naturalHeight
    if (!w || !h) throw new Error('Logo has no dimensions.')
    const scale = Math.min(1, 640 / Math.max(w, h))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(w * scale))
    canvas.height = Math.max(1, Math.round(h * scale))
    canvas.getContext('2d')!.drawImage(image, 0, 0, canvas.width, canvas.height)
    return await new Promise<Blob>((resolve, reject) => canvas.toBlob(b => b ? resolve(b) : reject(new Error('Could not read logo.')), 'image/png'))
  } finally { URL.revokeObjectURL(url) }
}

export function BrandPage() {
  const { catalog, setCatalog, error } = useBrands()
  const [id, setId] = useState('')
  const [form, setForm] = useState(blank)
  const [isDefault, setDefault] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  function edit(key: string, data: Catalog) {
    setId(key)
    setForm(data.templates[key] ?? blank)
    setDefault(key === data.default || (!key && !Object.keys(data.templates).length))
    setFile(null)
    setRevision(n => n + 1)
    setMessage('')
  }
  async function save(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setMessage('')
    try {
      const data = new FormData()
      data.set('template', JSON.stringify({ ...form, id: id || null, default: isDefault }))
      if (file) data.set('logo', await logoPng(file), 'logo.png')
      const response = await fetch(window.location.origin + '/api/brands', { method: 'POST', body: data })
      const result = await response.json()
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Check the brand fields and try again.')
      setCatalog(result)
      edit(result.id, result)
      setMessage('Brand saved.')
    } catch (err) { setMessage(err instanceof Error ? err.message : 'Could not save brand.') }
    finally { setBusy(false) }
  }
  return <section><h1>Brand<em>.</em></h1>
    <form onSubmit={save}><fieldset disabled={busy} className="brand-form">
      <label className="brand-field">Template<select value={id} onChange={e => edit(e.target.value, catalog)}>
        <option value="">New template</option>{Object.entries(catalog.templates).map(([key, b]) =>
          <option key={key} value={key}>{b.name}{key === catalog.default ? ' (default)' : ''}</option>)}
      </select></label>
      <label className="brand-field">Name<input className="instructions" required maxLength={60} value={form.name} onChange={e => setForm({ ...form, name: e.target.value })}/></label>
      <label className="brand-field">Caption font<select value={form.font} onChange={e => setForm({ ...form, font: e.target.value })}>
        {['Montserrat', 'Avenir Next', 'DIN Condensed', 'Futura', 'Didot', 'Baskerville', 'Helvetica Neue', 'Arial', 'Georgia', 'Verdana'].map(f => <option key={f}>{f}</option>)}
      </select></label>
      <div className="chips">{(['primary', 'accent'] as const).map(key => <label className="chip" key={key}>
        <input className="swatch" type="color" value={form[key]} onChange={e => setForm({ ...form, [key]: e.target.value })}/>
        {key === 'primary' ? 'Primary color' : 'Accent color'}</label>)}</div>
      <label className="brand-field">Corner logo (PNG or SVG)<input key={revision} type="file" accept=".svg,.png,image/svg+xml,image/png" onChange={e => setFile(e.target.files?.[0] ?? null)}/></label>
      {form.logo && <button className="compact-button" type="button" onClick={() => { setForm({ ...form, logo: null }); setFile(null); setRevision(n => n + 1) }}>Remove saved logo</button>}
      <label className="brand-field">End-card handle<input className="instructions" placeholder="@yourname" maxLength={64} value={form.handle} onChange={e => setForm({ ...form, handle: e.target.value })}/></label>
      <label><input type="checkbox" checked={isDefault} onChange={e => setDefault(e.target.checked)}/> Use as default brand</label>
      <button className="primary">{busy ? 'Saving…' : 'Save brand'}</button>
    </fieldset></form>
    {(message || error) && <p role="status">{message || error}</p>}
  </section>
}
