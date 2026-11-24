const chunkSize = 8 * 1024 * 1024
type Upload = { id: string; status: string; received: number; size: number }

function key(file: File) {
  return 'clipforge:upload:' + JSON.stringify([file.name, file.size, file.lastModified])
}

function savedUpload(file: File) {
  try { return localStorage.getItem(key(file)) }
  catch { return null }
}

export function originalFile(id: string, file: File) {
  try {
    const fingerprint = localStorage.getItem('clipforge:upload-file:' + id)
    return !fingerprint || fingerprint === key(file)
  } catch { return true }
}

export async function prepareUpload(file: File, options: Record<string, string | boolean>, chat: File | null) {
  const saved = savedUpload(file)
  if (saved) {
    const response = await fetch('/api/uploads/' + encodeURIComponent(saved))
    if (response.ok) {
      const state: Upload = await response.json()
      if (state.status === 'uploading' || state.received === state.size) return state.id
    } else if (response.status !== 404) throw new Error('Could not check the saved upload. Try again.')
  }

  const metadata = JSON.stringify({ name: file.name, size: file.size, ...options })
  const form = new FormData()
  if (chat) {
    form.set('metadata', metadata)
    form.set('chat', chat)
  }
  const response = await fetch(chat ? '/api/uploads/with-chat' : '/api/uploads', {
    method: 'POST', headers: chat ? undefined : { 'Content-Type': 'application/json' }, body: chat ? form : metadata,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Could not create the upload.')
  }
  const state: Upload = await response.json()
  try {
    localStorage.setItem(key(file), state.id)
    localStorage.setItem('clipforge:upload-file:' + state.id, key(file))
  } catch { /* Resume is also available on the job page. */ }
  return state.id
}

export async function transfer(id: string, file: File) {
  const url = '/api/uploads/' + encodeURIComponent(id)
  let offset = 0
  let checkOffset = true
  let retries = 0
  for (;;) {
    try {
      // Reconcile after a reload or lost acknowledgement, including the final PUT.
      if (checkOffset) {
        const response = await fetch(url, { cache: 'no-store' })
        if (!response.ok) throw new Error('Could not check upload progress.')
        const state: Upload = await response.json()
        if (state.size !== file.size) throw new Error('Choose the original video to resume.')
        if (state.received > offset) retries = 0
        offset = state.received
        checkOffset = false
        if (offset < file.size && state.status !== 'uploading') throw new Error('This upload is no longer active.')
      }
      if (offset === file.size) break
      if (retries > 5) throw new Error('Upload paused after five retries.')
      const chunk = file.slice(offset, offset + chunkSize)
      const response = await fetch(url + '?offset=' + offset, { method: 'PUT', body: chunk })
      if (!response.ok) throw new Error('Could not send the next chunk.')
      const state: Upload = await response.json()
      offset = state.received
      retries = 0
    } catch (error) {
      if (retries > 5) throw error
      if (retries < 5) await new Promise(resolve => setTimeout(resolve, 500 * 2 ** retries))
      // Even the last allowed attempt may have been accepted before the link dropped.
      retries++
      checkOffset = true
    }
  }
  try {
    if (savedUpload(file) === id) localStorage.removeItem(key(file))
    localStorage.removeItem('clipforge:upload-file:' + id)
  } catch { /* Storage is optional. */ }
}
