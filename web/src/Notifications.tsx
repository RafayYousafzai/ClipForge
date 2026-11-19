import { useEffect, useState } from 'react'

const supported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
const iphone = /iPhone|iPod/.test(navigator.userAgent)
type PushRegistration = { registration: ServiceWorkerRegistration; key: Uint8Array<ArrayBuffer> }

async function prepare() {
  await navigator.serviceWorker.register('/sw.js')
  const registration = await navigator.serviceWorker.ready
  const response = await fetch(window.location.origin + '/api/push/key')
  if (!response.ok) throw new Error('Push service unavailable.')
  const { key } = await response.json()
  return { registration, key: Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0)) }
}

export function Notifications({ id, active }: { id: string; active: boolean }) {
  const [setup, setSetup] = useState<PushRegistration | null>(null)
  const [busy, setBusy] = useState(false)
  const [enabled, setEnabled] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => {
    if (!active || !supported) return
    let current = true
    prepare().then(async value => {
      const sub = await value.registration.pushManager.getSubscription()
      if (current) {
        setSetup(value)
        try { setEnabled(!!sub && localStorage.getItem('clipforge:push:' + id) === sub.endpoint) }
        catch { setEnabled(false) }
      }
    }).catch(() => { if (current) setMessage('Notifications unavailable. Reload to try again.') })
    return () => { current = false }
  }, [id, active])

  async function notify() {
    if (!setup) return
    setBusy(true)
    setMessage('')
    try {
      if (await Notification.requestPermission() !== 'granted') throw new Error('Allow notifications in browser settings to receive job updates.')
      const sub = await setup.registration.pushManager.getSubscription() ?? await setup.registration.pushManager.subscribe({
        userVisibleOnly: true, applicationServerKey: setup.key,
      })
      const response = await fetch(window.location.origin + '/api/push/subscribe', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_id: id, subscription: sub }) })
      if (!response.ok) throw new Error('Could not enable notifications. Try again.')
      setEnabled(true)
      try { localStorage.setItem('clipforge:push:' + id, sub.endpoint) }
      catch { /* The server still has the subscription when local storage is unavailable. */ }
    } catch (err) { setMessage(err instanceof Error ? err.message : 'Could not enable notifications.') }
    finally { setBusy(false) }
  }
  if (!active) return null
  return <section className="notifications" aria-label="Job notifications">
    <p>{enabled ? "You can close this tab — we'll notify you when it's ready." :
      'You can close this tab and return using your job link.'}</p>
    {supported && !enabled && <button className="compact-button" disabled={!setup || busy} onClick={notify}>Notify me when done</button>}
    {!supported && !iphone && <p>Push notifications are unavailable in this browser.</p>}
    {iphone && !matchMedia('(display-mode: standalone)').matches && <p>Add to Home Screen to get notifications</p>}
    <span role="status">{message}</span>
  </section>
}
