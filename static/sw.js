// GM FormPilot: Mobile PWA Service Worker v1.0
const CACHE_NAME = "gm-formpilot-v1";
const ASSETS_TO_CACHE = [
  "/",
  "/static/index.html",
  "/static/app.js",
  "/static/manifest.json",
  "/static/icons/icon.svg",
  "https://cdn.tailwindcss.com",
  "https://unpkg.com/lucide@latest"
];

// Install Event
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll(ASSETS_TO_CACHE).catch((err) => {
        console.warn("PWA pre-cache warning:", err);
      });
    })
  );
  self.skipWaiting();
});

// Activate Event
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))
      );
    })
  );
  self.clients.claim();
});

// Fetch Event (Network first, cache fallback for navigation/static)
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);

  // Skip caching API calls and WebSocket connections
  if (url.pathname.startsWith("/api") || url.pathname.startsWith("/ws")) {
    return;
  }

  event.respondWith(
    fetch(event.request)
      .then((response) => {
        if (response && response.status === 200) {
          const responseClone = response.clone();
          caches.open(CACHE_NAME).then((cache) => {
            cache.put(event.request, responseClone);
          });
        }
        return response;
      })
      .catch(() => {
        return caches.match(event.request).then((cachedResponse) => {
          if (cachedResponse) {
            return cachedResponse;
          }
          if (event.request.mode === "navigate") {
            return caches.match("/");
          }
        });
      })
  );
});

