/*
 * Fortitude's service worker: alerts, and nothing else.
 *
 * It shows the push the api sends (`{title, body, deep_link}`, see
 * `fortitude_api.alerts`) and opens its screen when tapped. It caches nothing
 * and intercepts no request, so a stale price can never be served from here.
 * Only a path on this app is ever opened: a link that is not one opens /home.
 */

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

function samePath(link) {
  return typeof link === 'string' && link.startsWith('/') && !link.startsWith('//')
    ? link
    : '/home';
}

self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const title = typeof data.title === 'string' && data.title ? data.title : 'Fortitude';
  event.waitUntil(
    self.registration.showNotification(title, {
      body: typeof data.body === 'string' ? data.body : '',
      icon: '/icons/icon-192.png',
      data: { link: samePath(data.deep_link) },
    }),
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const link = samePath(event.notification.data && event.notification.data.link);
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((wins) => {
      for (const win of wins) {
        if ('focus' in win) {
          win.navigate(link);
          return win.focus();
        }
      }
      return self.clients.openWindow(link);
    }),
  );
});
