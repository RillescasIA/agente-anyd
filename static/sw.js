// Minimal pass-through Service Worker for Agente ANyD PWA installability.
// Always hits the network so FastAPI/SQLite views stay real-time and never serve stale clinical data.
self.addEventListener("install", (event) => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  event.respondWith(fetch(event.request));
});
