// Cairnstone NAS service worker (served as /sw.js): makes the web interface installable as an app and shows the NAS's
// alerts (Web Push, webpush.py) while the app is closed. It caches nothing but a small offline page - the NAS is
// the app, and an out-of-date copy of it would only mislead.
const OFFLINE = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cairnstone NAS</title><body style="margin:0;display:grid;place-items:center;height:100vh;background:#0a1018;color:#cfd8e3;font:15px system-ui">
<div style="text-align:center;padding:24px"><div style="font-size:40px">📡</div><h2>Can't reach your NAS</h2>
<p style="color:#8a99ab">Check that you're on your home network or connected with Tailscale / VPN.</p>
<button onclick="location.reload()" style="padding:8px 18px;border-radius:8px;border:0;background:#38bdd0;color:#062028;font:inherit">Try again</button></div>`;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return;          // (everything else goes straight to the NAS)
  e.respondWith(fetch(e.request).catch(() => new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});

self.addEventListener("push", (e) => {
  let m = {};
  try { m = e.data ? e.data.json() : {}; } catch { m = { title: e.data ? e.data.text() : "" }; }
  const icon = { critical: "🔴 ", warning: "🟠 " }[m.level] || "";
  e.waitUntil(self.registration.showNotification(icon + (m.title || "Cairnstone NAS"), {
    body: m.body || "", tag: m.tag || undefined, renotify: !!m.tag, timestamp: (m.time || Date.now() / 1000) * 1000,
    icon: "/static/img/icon-192.png", badge: "/static/img/badge-96.png",
    requireInteraction: m.level === "critical", data: { url: "/" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const w = wins.find((c) => new URL(c.url).origin === self.location.origin);
    if (w) return w.focus();
    return self.clients.openWindow((e.notification.data && e.notification.data.url) || "/");
  })());
});
