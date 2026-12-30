// Sluh novosti - service worker: stranica radi i bez interneta (zadnje učitane vijesti).
// Uvijek prvo pokuša mrežu (svježe vijesti), a spremljenu kopiju koristi samo kad mreže nema.
const CACHE = 'sluh-novosti-v5';
const CORE = ['./', 'index.html', 'feed.xml', 'manifest.webmanifest',
  'icons/icon-192.png', 'icons/icon-512.png', 'icons/apple-touch-icon.png', 'icons/favicon-32.png', 'icons/icon.svg'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(CORE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET' || new URL(req.url).origin !== self.location.origin) return; // vanjske poveznice ne diramo
  e.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
        return res;
      })
      .catch(() => caches.match(req).then((r) => r || caches.match('index.html')))
  );
});

// Obavijesti: poruka ne nosi tekst, pa se zadnja vijest dohvati s Workera (adresa se zapiše pri prijavi).
const PUSH_WORKER_URL = 'https://sluh-novosti.shoxilabs-dev.workers.dev';

self.addEventListener('push', (e) => {
  const fallback = { title: 'Sluh novosti', body: 'Stigle su nove vijesti.', url: './' };
  e.waitUntil(
    (PUSH_WORKER_URL ? fetch(PUSH_WORKER_URL + '/latest', { cache: 'no-store' }).then((r) => r.json()) : Promise.resolve(fallback))
      .catch(() => fallback)
      .then((m) => self.registration.showNotification(m.title || fallback.title, {
        body: m.body || fallback.body,
        icon: 'icons/icon-192.png',
        badge: 'icons/icon-192.png',
        lang: 'hr',
        tag: 'sluh-novosti',
        renotify: true,
        vibrate: [300, 150, 300, 150, 300], // gluhi ne čuju zvuk obavijesti - jasna vibracija
        data: { url: m.url || './' },
      }))
  );
});

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const url = new URL(e.notification.data && e.notification.data.url || './', self.registration.scope).href;
  e.waitUntil(clients.openWindow(url));
});
