/* Service worker básico: guarda a "casca" da app para abrir rapidamente e funcionar sem rede.
   Os dados (/api) vão sempre ao servidor — nunca ficam em cache. */
const CACHE = "refeitorio-v1.0.0-c";
const SHELL = [
  "/",
  "/static/css/styles.css",
  "/static/css/tema.css",
  "/static/fonts/archivo.woff2",
  "/static/js/app.js",
  "/manifest.json",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/apple-touch-icon.png",
  "/static/icons/favicon-48.png",
  "/static/icons/icon.svg",
  "/static/img/logo-gni-claro.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/cozinha/") || url.pathname.startsWith("/admin/")
      || url.pathname.startsWith("/avatar/")) return; // sempre rede (dados e fotografias não ficam em cache)

  // Rede primeiro (para receber atualizações), cache como alternativa sem ligação
  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
        }
        return res;
      })
      .catch(() => caches.match(req).then((hit) => hit || (req.mode === "navigate" ? caches.match("/") : undefined)))
  );
});
