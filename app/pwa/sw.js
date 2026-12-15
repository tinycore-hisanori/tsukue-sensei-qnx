// つくえ先生 PWA: only the app shell is cached (so the icon opens even on a flaky line).
// Live data (video, HLS, WebRTC, feed, commands) always goes to the network.
const SHELL = 'tsukue-shell-v1';
self.addEventListener('install', e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(['/possess', '/api/possess/pwa/icon-192.png'])).catch(() => {}));
  self.skipWaiting();
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== SHELL).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method === 'GET' && u.pathname === '/possess') {       // network first, cached shell offline
    e.respondWith(fetch(e.request).then(r => { const c = r.clone(); caches.open(SHELL).then(x => x.put('/possess', c)); return r; })
                                  .catch(() => caches.match('/possess')));
  }
});
