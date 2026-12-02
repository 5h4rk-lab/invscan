/* invscan service worker. Never caches /api (stock must be live). The page and its scripts are network-first,
   so a new deploy is picked up at once and never stuck behind an old copy; if there is no network the last copy is used.
   Fonts, icons and the code reader are cached for speed. Bump VERSION to drop old caches. */
const VERSION = "invscan-v1";
const SHELL = ["/", "/static/app.js", "/static/app.css", "/static/manifest.webmanifest", "/static/fonts/plexsans.woff2", "/static/brand/icon-192.png", "/static/brand/icon-64.png", "/static/vendor/zxing-reader.js"];
const OFFLINE = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0A1830"><title>invscan: offline</title>
<style>body{margin:0;min-height:100dvh;display:grid;place-items:center;background:#0A1830;color:#E8EEF8;font:16px/1.5 system-ui,sans-serif;padding:24px;text-align:center}
main{max-width:340px}h1{font-size:22px;margin:0 0 8px}p{color:#B6C3D8;margin:0 0 20px}a{display:inline-block;font-weight:650;line-height:48px;padding:0 24px;border-radius:12px;background:#E4AE2A;color:#1C1503;text-decoration:none}a:focus-visible{outline:3px solid #2461D1;outline-offset:3px}</style></head>
<body><main><h1>No connection</h1><p>invscan cannot reach the server. Nothing was lost. Check the wifi, then try again.</p><a href="/">Try again</a></main></body></html>`;

self.addEventListener("install", e => { e.waitUntil(caches.open(VERSION).then(c => Promise.allSettled(SHELL.map(u => c.add(u)))).then(() => self.skipWaiting())); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== VERSION).map(k => caches.delete(k)))).then(() => self.clients.claim())); });

async function networkFirst(req, fallbackPage) {
  const cache = await caches.open(VERSION);
  try {
    const r = await fetch(req);
    if (r.ok) cache.put(req, r.clone());
    return r;
  } catch {
    const hit = await cache.match(req, { ignoreSearch: true });
    if (hit) return hit;
    if (fallbackPage) return new Response(OFFLINE, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
    return Response.error();
  }
}
async function cacheFirst(req) {
  const cache = await caches.open(VERSION), hit = await cache.match(req);
  if (hit) return hit;
  const r = await fetch(req);
  if (r.ok) cache.put(req, r.clone());
  return r;
}
self.addEventListener("fetch", e => {
  const req = e.request, u = new URL(req.url);
  if (req.method !== "GET" || u.origin !== location.origin) return;
  if (u.pathname.startsWith("/api/") || u.pathname.startsWith("/media/") || u.pathname.startsWith("/labels")) return;  // live data: straight to the network
  if (req.mode === "navigate") return e.respondWith(networkFirst(new Request("/"), true));
  if (/^\/static\/(app\.(js|css)|manifest\.webmanifest)$/.test(u.pathname) || u.pathname === "/") return e.respondWith(networkFirst(req));
  if (u.pathname.startsWith("/static/vendor/tess/")) return;  // the text reader is large: leave it to the browser cache
  if (u.pathname.startsWith("/static/")) return e.respondWith(cacheFirst(req));
});
