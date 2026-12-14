const CACHE_NAME = "udaan-highfive-member-v10";
const STATIC_SHELL = [
  "/static/css/app.css?v=10",
  "/static/js/app.js?v=10",
  "/static/js/map3d.js?v=10",
  "/static/icons/udaan-192.png",
  "/static/icons/udaan-512.png",
  "/static/udaan-banner-white.png",
  "/static/img/dunes_stage.jpg",
  "/static/img/fort_sunrise.jpg",
  "/static/img/bonfire_night.jpg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_SHELL)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      caches.match(req).then((cached) => {
        const net = fetch(req)
          .then((resp) => {
            if (resp && resp.status === 200) {
              const copy = resp.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
            }
            return resp;
          })
          .catch(() => cached);
        return cached || net;
      })
    );
  }
});

// Real Lock-Screen Web Push Notifications for iPhone PWA + Android + Desktop
self.addEventListener("push", (event) => {
  let payload = {
    title: "UDAAN : HIGH FIVE",
    body: "You have a new conference update!",
    url: "/alerts",
    tag: "udaan-alert",
    icon: "/static/icons/udaan-192.png"
  };
  try {
    if (event.data) {
      const parsed = event.data.json();
      payload = Object.assign(payload, parsed);
    }
  } catch (_) {
    if (event.data) {
      payload.body = event.data.text();
    }
  }

  event.waitUntil(
    self.registration.showNotification(payload.title || "UDAAN : HIGH FIVE", {
      body: payload.body || "",
      icon: payload.icon || "/static/icons/udaan-192.png",
      badge: "/static/icons/udaan-192.png",
      tag: payload.tag || "udaan-alert",
      renotify: true,
      vibrate: [180, 90, 180],
      data: { url: payload.url || "/alerts" }
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || "/alerts";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if ("focus" in client) {
          client.focus();
          if ("navigate" in client) {
            return client.navigate(targetUrl).catch(() => client);
          }
          return client;
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
    })
  );
});
