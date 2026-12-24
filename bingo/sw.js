// Houdt een kopie van de bingosite op het apparaat, zodat hij blijft werken als internet of de site uitvalt.
const CACHE = 'bingo-v5';
const VOICE = 'bingo-stem-v3';   // opnames van de stemmen: veranderen niet, dus eerst de bewaarde kopie
const FILES = ['./', './top2000.json', './bowlby.woff2', './figtree-500.woff2', './figtree-700.woff2'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k.startsWith('bingo-') && k !== CACHE && k !== VOICE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.endsWith('.mp3')) {
    e.respondWith(caches.open(VOICE).then(async c => {
      const hit = await c.match(url.pathname); if (hit) return hit;
      const r = await fetch(e.request); if (r.status === 200) c.put(url.pathname, r.clone()); return r;
    }));
    return;
  }
  const key = e.request.mode === 'navigate' ? './' : e.request;
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(key, { ignoreSearch: true });
    const network = fetch(e.request).then(r => {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      cache.put(key, r.clone());
      return r;
    });
    if (!cached) return network;
    // Eerst het netwerk, maar na 3 seconden of bij een fout de bewaarde kopie.
    network.catch(() => {});
    const timeout = new Promise(res => setTimeout(() => res(cached), 3000));
    return Promise.race([network.catch(() => cached), timeout]);
  })());
});
