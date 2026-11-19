self.addEventListener('push', event => {
  const { job_id, title } = event.data.json()
  if (!/^[a-zA-Z0-9-]+$/.test(job_id)) return
  event.waitUntil(self.registration.showNotification(title, {
    icon: '/icon-192.png', tag: job_id, data: { path: '/job/' + job_id },
  }))
})

self.addEventListener('notificationclick', event => {
  event.notification.close()
  const url = new URL(event.notification.data.path, self.location.origin).href
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    const job = windows.find(client => client.url === url)
    if (job) return job.focus()
    return self.clients.openWindow(url)
  })())
})
