// ==UserScript==
// @name         Kinora Stream Scraper
// @namespace    https://kinora.com.co/
// @version      2.0.0
// @description  Encuentra m3u8/mp4 en cualquier página y prueba si servirían como provider de Kinora (sin cookies, con Referer, segmento real, sin DRM).
// @author       Kinora
// @license      MIT
// @homepageURL  https://github.com/Kinoraaa/Kinora/tree/main/tools/stream_scraper
// @downloadURL  https://raw.githubusercontent.com/Kinoraaa/Kinora/main/tools/stream_scraper/kinora-stream-scraper.user.js
// @updateURL    https://raw.githubusercontent.com/Kinoraaa/Kinora/main/tools/stream_scraper/kinora-stream-scraper.user.js
// @match        *://*/*
// @run-at       document-start
// @grant        GM_download
// @grant        GM_setClipboard
// @grant        GM_notification
// @grant        GM_xmlhttpRequest
// @grant        GM_registerMenuCommand
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        unsafeWindow
// @connect      *
// ==/UserScript==

/*
 * Qué necesita la VM de Kinora para usar un enlace (streams/hls_local.py):
 *   · Pedirlo SIN cookies del navegador, con UA de Chrome y como mucho un Referer.
 *   · Que la playlist y el primer segmento respondan desde otra IP (la de la VM).
 *   · Segmentos TS/fMP4 reales (el proxy no limpia segmentos disfrazados de imagen).
 *   · Sin DRM (Widevine/FairPlay). AES-128 sí sirve: el proxy reescribe la clave.
 *
 * Este script prueba todo lo anterior desde tu navegador. Lo único que no puede
 * comprobar es la IP: para eso, «Copiar para VM» y en la VM:
 *   python3 tools/stream_scraper/probe_stream_urls.py -      (pega y Ctrl+D)
 */

(function () {
  "use strict";

  const VERSION = "2.0.0";
  const FRAME_KEY = "__KINORA_SCRAPER_FRAME_V2__";
  const STORE_KEY = "__KINORA_SCRAPER_STORE_V2__";

  // Interruptor global (menú de Tampermonkey/Violentmonkey). Apagado = no engancha nada.
  const ENABLED = GM_getValue("enabled", true);
  try {
    GM_registerMenuCommand(ENABLED ? "⏸ Pausar Kinora Scraper" : "▶ Activar Kinora Scraper", () => {
      GM_setValue("enabled", !ENABLED);
      location.reload();
    });
  } catch {
    /* gestor sin menú */
  }
  if (!ENABLED) return;
  if (unsafeWindow[FRAME_KEY]) return;
  unsafeWindow[FRAME_KEY] = true;

  // ── Config ───────────────────────────────────────────────────
  const MAX_ENTRIES = 400;
  const MAX_BODY_SNIFF = 64000;
  const MAX_LOGS = 120;
  const MAX_LIST_RENDER = 120;
  const UI_DEBOUNCE_MS = 250;
  const PROBE_TIMEOUT_MS = 7000;
  const PROBE_CONCURRENCY = 3;
  const PLAYLIST_MAX = 200000;
  const SEGMENT_BYTES = 4095;
  const AUTO_PROBE_TOP = 10;
  const MIN_TTL_OK_S = 20 * 60; // un enlace que caduca antes no aguanta la caché de 20 min
  const UA =
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

  const IS_TOP = (() => {
    try {
      return window.self === window.top;
    } catch {
      return false;
    }
  })();

  const MEDIA_RE = /\.(m3u8|mp4|m4v|webm|mkv|mpd|m3u)(?:[?#].*)?$/i;
  const SEGMENT_RE = /\.(ts|m4s|aac)(?:[?#].*)?$/i;
  const LIVE_RE =
    /(?:\/live(?:\/|$)|\/channel(?:s)?\/|\/iptv\/|livestream|chunklist|\/hls\/live)/i;
  const EMBED_RE = /(?:\/embed\/|\/e\/|\/v\/|\/player\/|player\.|embed\.)/i;
  // Publicidad y medición: sus mp4/m3u8 son anuncios, nunca el contenido.
  const AD_RE =
    /doubleclick|googlesyndication|googleads|imasdk|adservice|\/vast|vast\.xml|vmap|preroll|\/ads?\/|adserver|popads|popcash|exoclick|juicyads|propellerads|adsterra|onclicka|hilltopads|trafficjunky|facebook\.com\/tr|hotjar|analytics|gtm\.js|\/pixel|beacon/i;

  const SESSION_QS =
    /[?&](?:token|auth|signature|sig|s|e|exp|expires|ttl|jwt|session|sid|uid|hash|hdnea|hdnts|policy|key-pair-id|md5|st)=/i;
  const IP_PARAM_RE = /[?&](?:ip|ipaddr|cip|client_?ip|uip|addr)=([^&#]+)/i;
  const IPV4_RE = /(?:^|[^\d.])((?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3})(?![\d.])/;

  // ── Estado compartido entre frames del mismo origen ─────────────
  function makeStore() {
    return {
      found: new Map(),
      logs: [],
      uiReady: false,
      badgeEl: null,
      panelEl: null,
      tab: "providers",
      dirty: false,
      uiTimer: 0,
      probing: false,
      probeQueue: [],
      probeActive: 0,
    };
  }

  function getStore() {
    try {
      if (window.top && window.top !== window) {
        void window.top.location.href; // lanza si es de otro origen
        if (!window.top[STORE_KEY]) window.top[STORE_KEY] = makeStore();
        return window.top[STORE_KEY];
      }
    } catch {
      /* otro origen: cada frame lleva su propio estado y avisa al top */
    }
    if (!unsafeWindow[STORE_KEY]) unsafeWindow[STORE_KEY] = makeStore();
    return unsafeWindow[STORE_KEY];
  }

  const store = getStore();
  const found = store.found;
  const logs = store.logs;
  const SHOW_UI = IS_TOP;

  // ── Utilidades ────────────────────────────────────────────────
  const now = () => new Date().toISOString();

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[c]);
  }

  function absUrl(u, base) {
    try {
      return new URL(u, base || location.href).href;
    } catch {
      return "";
    }
  }

  function hostOf(u) {
    try {
      return new URL(u).hostname.toLowerCase();
    } catch {
      return "";
    }
  }

  function originOf(u) {
    try {
      return new URL(u).origin;
    } catch {
      return "";
    }
  }

  function log(msg) {
    logs.push({ ts: now(), msg: String(msg).slice(0, 240) });
    if (logs.length > MAX_LOGS) logs.shift();
    scheduleUi();
  }

  function classify(url, contentType) {
    const u = String(url || "").toLowerCase();
    const ct = String(contentType || "").toLowerCase();
    if (/\.m3u8?(?:[?#]|$)/.test(u) || ct.includes("mpegurl") || /format=m3u8|type=m3u8/.test(u)) {
      return LIVE_RE.test(u) ? "live" : "hls";
    }
    if (/\.mpd(?:[?#]|$)/.test(u) || ct.includes("dash+xml")) return "dash";
    if (/\.(mp4|m4v|webm|mkv)(?:[?#]|$)/.test(u) || /video\/(mp4|webm)/.test(ct)) return "mp4";
    if (SEGMENT_RE.test(u)) return "segment";
    if (EMBED_RE.test(u)) return "embed";
    return "other";
  }

  function isMediaUrl(url) {
    if (!url || url.length > 3000) return false;
    if (/^(blob|data|about|javascript):/i.test(url)) return false;
    if (AD_RE.test(url)) return false;
    return MEDIA_RE.test(url) || LIVE_RE.test(url) || EMBED_RE.test(url) || SEGMENT_RE.test(url);
  }

  function shouldReadBody(url, contentType) {
    const ct = (contentType || "").toLowerCase();
    if (/mpegurl|dash\+xml|application\/json|text\/plain|javascript/.test(ct)) return true;
    return MEDIA_RE.test(url);
  }

  // ── Caducidad e indicios de IP en el enlace ────────────────────
  function decodeJwtExp(token) {
    try {
      const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      const json = JSON.parse(atob(part + "=".repeat((4 - (part.length % 4)) % 4)));
      return Number(json.exp) || 0;
    } catch {
      return 0;
    }
  }

  function linkHints(url) {
    const hints = { session: SESSION_QS.test(url), ttl_s: null, ip_in_url: "" };
    let exp = 0;
    const qs = url.match(/[?&](?:e|exp|expires|expiry|expire|validto|deadline|until)=(\d{9,13})\b/i);
    if (qs) exp = Number(qs[1]);
    const jwt = url.match(/eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]*/);
    if (!exp && jwt) exp = decodeJwtExp(jwt[0]);
    if (exp > 1e12) exp = Math.floor(exp / 1000);
    if (exp) hints.ttl_s = exp - Math.floor(Date.now() / 1000);
    const ipParam = url.match(IP_PARAM_RE);
    if (ipParam) hints.ip_in_url = decodeURIComponent(ipParam[1]);
    else {
      try {
        const parsed = new URL(url);
        const rest = parsed.pathname + parsed.search;
        const ip = rest.match(IPV4_RE);
        if (ip) hints.ip_in_url = ip[1];
      } catch {
        /* ignore */
      }
    }
    return hints;
  }

  // ── Registro de hallazgos ─────────────────────────────────────
  function addEntry(entry) {
    const url = absUrl(entry.url);
    if (!url || !isMediaUrl(url)) return;
    const key = url.split("#")[0];
    const type = entry.type || classify(key, entry.contentType);
    if (type === "other") return;

    const prev = found.get(key);
    if (prev) {
      // Se actualiza en el sitio: una prueba en curso guarda su resultado en este objeto.
      prev.hits++;
      if (entry.status != null) prev.status = entry.status;
      if (entry.contentType) prev.contentType = entry.contentType;
      if (prev.type === "embed" && type !== "embed") prev.type = type;
      if (!prev.foundIn && entry.foundIn) prev.foundIn = entry.foundIn;
      scheduleUi();
      return;
    }
    if (found.size >= MAX_ENTRIES) {
      for (const [k, v] of found) {
        if (v.type === "segment" || v.type === "embed") {
          found.delete(k);
          break;
        }
      }
      if (found.size >= MAX_ENTRIES) return;
    }

    const frameOrigin = entry.frameOrigin || location.origin;
    const next = {
      url: key,
      type,
      source: entry.source || "unknown",
      status: entry.status ?? null,
      contentType: entry.contentType || "",
      // Dónde apareció: el frame del player y la respuesta que contenía la URL.
      frameOrigin,
      embedHost: hostOf(frameOrigin),
      foundIn: entry.foundIn || "",
      page: entry.page || (IS_TOP ? location.href : document.referrer || location.href),
      host: hostOf(key),
      ts: now(),
      hits: 1,
      hints: linkHints(key),
      probe: null,
      verdict: null,
    };
    next.verdict = staticVerdict(next);
    found.set(key, next);

    if (["hls", "mp4", "dash", "live"].includes(next.type)) {
      log(`[${next.type}] ${next.host} ← ${next.embedHost} (${next.source})`);
    }
    scheduleUi();

    if (!IS_TOP) {
      try {
        window.top.postMessage({ __kinora_scraper__: 2, entry: next }, "*");
      } catch {
        /* ignore */
      }
    }
  }

  if (IS_TOP) {
    window.addEventListener("message", (ev) => {
      const d = ev.data;
      if (!d || d.__kinora_scraper__ !== 2 || !d.entry || typeof d.entry.url !== "string") return;
      const e = d.entry;
      // El frame que avisa solo puede declarar su propio origen.
      addEntry({
        url: e.url,
        type: typeof e.type === "string" ? e.type : "",
        source: `${String(e.source || "frame").slice(0, 40)}@frame`,
        status: Number.isFinite(e.status) ? e.status : null,
        contentType: String(e.contentType || "").slice(0, 120),
        frameOrigin: ev.origin && ev.origin !== "null" ? ev.origin : "",
        foundIn: typeof e.foundIn === "string" ? e.foundIn.slice(0, 2000) : "",
        page: typeof e.page === "string" ? e.page.slice(0, 2000) : "",
      });
    });
  }

  // ── Lectura de respuestas (para saber de qué API sale el enlace) ──
  function sniffBody(text, url) {
    if (!text || typeof text !== "string") return;
    const chunk = text.length > MAX_BODY_SNIFF ? text.slice(0, MAX_BODY_SNIFF) : text;

    if (chunk.includes("#EXTM3U")) {
      // Es una playlist: no hace falta buscar más URLs dentro.
      addEntry({ url, source: "body-extm3u", type: LIVE_RE.test(url) ? "live" : "hls" });
      return;
    }

    const urlRe =
      /https?:(?:\\?\/){2}[^\s"'<>]{6,600}?\.(?:m3u8|mp4|mpd|m4v|webm)(?:\?[^\s"'<>\\]{0,400})?/gi;
    let m;
    let hits = 0;
    while ((m = urlRe.exec(chunk)) && hits < 30) {
      const clean = m[0].replace(/\\\//g, "/").replace(/[),;]+$/, "");
      addEntry({ url: clean, source: "body", type: classify(clean), foundIn: url });
      hits++;
    }

    if (chunk[0] === "{" || chunk[0] === "[") {
      try {
        walkJson(JSON.parse(chunk), url, 0);
      } catch {
        /* JSON cortado o no-JSON */
      }
    }
  }

  function walkJson(node, apiUrl, depth) {
    if (depth > 6 || node == null) return;
    if (typeof node === "string") {
      if (/^https?:\/\//.test(node) && isMediaUrl(node)) {
        addEntry({ url: node, source: "json", type: classify(node), foundIn: apiUrl });
      }
      return;
    }
    if (Array.isArray(node)) {
      for (let i = 0; i < Math.min(node.length, 50); i++) walkJson(node[i], apiUrl, depth + 1);
      return;
    }
    if (typeof node === "object") {
      const keys = Object.keys(node).slice(0, 60);
      for (const k of keys) walkJson(node[k], apiUrl, depth + 1);
    }
  }

  // ── Ganchos de red ────────────────────────────────────────────
  const _fetch = unsafeWindow.fetch.bind(unsafeWindow);
  unsafeWindow.fetch = function (input, init) {
    const url = absUrl(typeof input === "string" ? input : input?.url || "");
    const p = _fetch(input, init);
    p.then((res) => {
      try {
        const ct = res.headers.get("content-type") || "";
        if (isMediaUrl(url)) addEntry({ url, source: "fetch", status: res.status, contentType: ct });
        if (shouldReadBody(url, ct) && !AD_RE.test(url)) {
          res.clone().text().then((t) => sniffBody(t, url)).catch(() => {});
        }
      } catch {
        /* ignore */
      }
    }).catch(() => {});
    return p;
  };

  const XO = unsafeWindow.XMLHttpRequest;
  const _open = XO.prototype.open;
  const _send = XO.prototype.send;
  XO.prototype.open = function (method, url, ...rest) {
    this.__ks = absUrl(url);
    return _open.call(this, method, url, ...rest);
  };
  XO.prototype.send = function (body) {
    this.addEventListener("load", function () {
      try {
        const url = this.__ks || "";
        const ct = this.getResponseHeader("content-type") || "";
        if (isMediaUrl(url)) addEntry({ url, source: "xhr", status: this.status, contentType: ct });
        const textual = this.responseType === "" || this.responseType === "text";
        if (textual && shouldReadBody(url, ct) && !AD_RE.test(url)) {
          const text = this.responseText;
          setTimeout(() => sniffBody(text, url), 0);
        }
      } catch {
        /* ignore */
      }
    });
    return _send.call(this, body);
  };

  function hookSrc(proto) {
    const desc = Object.getOwnPropertyDescriptor(proto, "src");
    if (!desc || !desc.set) return;
    Object.defineProperty(proto, "src", {
      configurable: true,
      enumerable: desc.enumerable,
      get: desc.get,
      set(v) {
        try {
          if (v) addEntry({ url: absUrl(String(v)), source: "media.src" });
        } catch {
          /* ignore */
        }
        return desc.set.call(this, v);
      },
    });
  }
  try {
    hookSrc(unsafeWindow.HTMLMediaElement.prototype);
    hookSrc(unsafeWindow.HTMLSourceElement.prototype);
  } catch {
    /* ignore */
  }

  // Lo que pidan workers o el propio <video> también queda en Resource Timing.
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        if (isMediaUrl(e.name)) addEntry({ url: e.name, source: "performance" });
      }
    }).observe({ type: "resource", buffered: true });
  } catch {
    /* navegador sin PerformanceObserver */
  }

  function scanDom(root) {
    try {
      const nodes = (root || document).querySelectorAll?.(
        "video[src], audio[src], source[src], iframe[src], embed[src], [data-src]"
      );
      if (!nodes) return;
      for (let i = 0; i < Math.min(nodes.length, 60); i++) {
        const el = nodes[i];
        const v = el.currentSrc || el.src || el.getAttribute("src") || el.getAttribute("data-src");
        if (v) addEntry({ url: absUrl(v), source: "dom." + el.tagName.toLowerCase() });
      }
    } catch {
      /* ignore */
    }
  }

  function watchDom() {
    let queued = false;
    const pending = [];
    new MutationObserver((muts) => {
      for (const mut of muts) {
        for (const n of mut.addedNodes || []) {
          if (n.nodeType === 1 && pending.length < 40) pending.push(n);
        }
      }
      if (queued || !pending.length) return;
      queued = true;
      requestAnimationFrame(() => {
        queued = false;
        const batch = pending.splice(0, 40);
        for (const el of batch) {
          const tag = el.tagName;
          if (/^(VIDEO|AUDIO|SOURCE|IFRAME|EMBED)$/.test(tag)) {
            const v = el.src || el.getAttribute?.("src");
            if (v) addEntry({ url: absUrl(v), source: "dom.mut" });
          }
          if (el.querySelector?.("video,source,iframe,embed")) scanDom(el);
        }
      });
    }).observe(document.documentElement, { childList: true, subtree: true });
  }

  // ── Probe «como la VM» ───────────────────────────────────────
  function gmRequest(url, { headers = {}, anonymous = true, binary = false, maxBytes = 0 } = {}) {
    return new Promise((resolve) => {
      if (typeof GM_xmlhttpRequest !== "function") {
        resolve({ error: "no_gm", status: 0, headers: {}, text: "", bytes: null });
        return;
      }
      const req = {
        method: "GET",
        url,
        headers: Object.assign({ "User-Agent": UA, Accept: "*/*" }, headers),
        timeout: PROBE_TIMEOUT_MS,
        anonymous, // sin cookies: así llega la VM
        responseType: binary ? "arraybuffer" : "text",
        onload: (res) => {
          const map = {};
          String(res.responseHeaders || "").split(/\r?\n/).forEach((line) => {
            const i = line.indexOf(":");
            if (i > 0) map[line.slice(0, i).trim().toLowerCase()] = line.slice(i + 1).trim();
          });
          resolve({
            status: res.status,
            headers: map,
            finalUrl: res.finalUrl || url,
            text: binary ? "" : String(res.responseText || "").slice(0, maxBytes || PLAYLIST_MAX),
            bytes: binary && res.response ? new Uint8Array(res.response).slice(0, SEGMENT_BYTES + 1) : null,
          });
        },
        onerror: () => resolve({ error: "red", status: 0, headers: {}, text: "", bytes: null }),
        ontimeout: () => resolve({ error: "timeout", status: 0, headers: {}, text: "", bytes: null }),
      };
      if (binary) req.headers.Range = `bytes=0-${SEGMENT_BYTES}`;
      GM_xmlhttpRequest(req);
    });
  }

  function parsePlaylist(text, baseUrl) {
    const out = { isMaster: false, variants: [], segments: [], duration: 0, key: "", drm: false, map: "" };
    if (!text || !text.includes("#EXTM3U")) return null;
    const lines = text.split(/\r?\n/).map((l) => l.trim());
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (line.startsWith("#EXT-X-STREAM-INF")) {
        out.isMaster = true;
        const bw = Number((line.match(/BANDWIDTH=(\d+)/) || [])[1] || 0);
        const next = lines.slice(i + 1).find((l) => l && !l.startsWith("#"));
        if (next) out.variants.push({ url: absUrl(next, baseUrl), bw });
      } else if (line.startsWith("#EXTINF:")) {
        out.duration += parseFloat(line.slice(8)) || 0;
        const next = lines.slice(i + 1).find((l) => l && !l.startsWith("#"));
        if (next && out.segments.length < 3) out.segments.push(absUrl(next, baseUrl));
        if (next) out.segmentCount = (out.segmentCount || 0) + 1;
      } else if (line.startsWith("#EXT-X-KEY") || line.startsWith("#EXT-X-SESSION-KEY")) {
        const method = (line.match(/METHOD=([A-Z0-9-]+)/) || [])[1] || "";
        if (method && method !== "NONE") out.key = method;
        if (/SAMPLE-AES|KEYFORMAT="(?:com\.widevine|com\.apple\.streamingkeydelivery|com\.microsoft\.playready)/i.test(line)) {
          out.drm = true;
        }
      } else if (line.startsWith("#EXT-X-MAP")) {
        const uri = (line.match(/URI="([^"]+)"/) || [])[1];
        if (uri) out.map = absUrl(uri, baseUrl);
      }
    }
    out.variants.sort((a, b) => b.bw - a.bw);
    return out;
  }

  // Qué hay realmente en los primeros bytes de un segmento o de un mp4.
  function sniffMedia(bytes) {
    if (!bytes || !bytes.length) return "vacío";
    const b = bytes;
    const ascii = (from, len) => String.fromCharCode(...b.slice(from, from + len));
    const tsAt = (i) => b[i] === 0x47 && (b.length <= i + 188 || b[i + 188] === 0x47);
    if (tsAt(0)) return "ts";
    if (["ftyp", "styp", "moof", "sidx", "moov"].includes(ascii(4, 4))) return "fmp4";
    if (ascii(0, 3) === "ID3") return "ts"; // audio/ts con cabecera ID3
    if (b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3) return "webm";
    const isImage =
      (b[0] === 0x89 && ascii(1, 3) === "PNG") || (b[0] === 0xff && b[1] === 0xd8) || ascii(0, 3) === "GIF";
    if (isImage) {
      for (let i = 8; i < Math.min(b.length - 188, 2048); i++) if (tsAt(i)) return "ts_disfrazado";
      return "imagen";
    }
    const head = ascii(0, 64).trimStart().toLowerCase();
    if (head.startsWith("<") || head.startsWith("{")) return "html";
    return "desconocido";
  }

  // Intentos de menos a más: lo primero que funcione es lo que necesita la VM.
  function headerPlans(entry) {
    const origin = entry.frameOrigin || originOf(entry.page) || "";
    const plans = [{ mode: "sin headers", headers: {}, anonymous: true }];
    if (origin) {
      plans.push({ mode: "referer", headers: { Referer: origin + "/" }, anonymous: true });
      plans.push({ mode: "referer+origin", headers: { Referer: origin + "/", Origin: origin }, anonymous: true });
      plans.push({ mode: "cookies", headers: { Referer: origin + "/", Origin: origin }, anonymous: false });
    }
    return plans;
  }

  async function probeHls(entry, plan) {
    const res = await gmRequest(entry.url, plan);
    const step = { status: res.status, error: res.error || "" };
    if (res.error || res.status < 200 || res.status >= 300) return { ok: false, step };
    let pl = parsePlaylist(res.text, res.finalUrl);
    if (!pl) return { ok: false, step: { ...step, error: "no es m3u8" } };
    const info = { master: pl.isMaster, variants: pl.variants.length };
    if (pl.isMaster && pl.variants.length) {
      const media = await gmRequest(pl.variants[0].url, plan);
      if (media.error || media.status < 200 || media.status >= 300) {
        return { ok: false, step: { status: media.status, error: media.error || "variante falla" }, info };
      }
      pl = parsePlaylist(media.text, media.finalUrl);
      if (!pl) return { ok: false, step: { status: media.status, error: "variante no es m3u8" }, info };
    }
    Object.assign(info, {
      segments: pl.segmentCount || 0,
      duration_s: Math.round(pl.duration),
      key: pl.key,
      drm: pl.drm,
      fmp4: Boolean(pl.map),
      segmentHost: hostOf(pl.segments[0] || ""),
    });
    // Señuelo: playlist de 1-2 segmentos cortos (típico «video no disponible»).
    if (pl.segmentCount && pl.segmentCount <= 2 && pl.duration < 15) info.decoy = true;
    const firstSeg = pl.map || pl.segments[0];
    if (firstSeg && !pl.drm) {
      const seg = await gmRequest(firstSeg, { ...plan, binary: true });
      info.segmentStatus = seg.status || seg.error;
      info.segment = seg.error || seg.status >= 400 ? `HTTP ${seg.status || seg.error}` : sniffMedia(seg.bytes);
    }
    return { ok: true, step, info };
  }

  async function probeFile(entry, plan) {
    const res = await gmRequest(entry.url, { ...plan, binary: true });
    const step = { status: res.status, error: res.error || "" };
    if (res.error || res.status < 200 || res.status >= 300) return { ok: false, step };
    const info = {
      segment: sniffMedia(res.bytes),
      ranges: res.status === 206 || /bytes/i.test(res.headers["accept-ranges"] || ""),
      size: Number((res.headers["content-range"] || "").split("/")[1] || res.headers["content-length"] || 0),
    };
    return { ok: true, step, info };
  }

  async function probeOne(key) {
    const entry = found.get(key);
    if (!entry || entry.probe?.pending) return;
    if (!["hls", "live", "mp4"].includes(entry.type)) return;
    entry.probe = { pending: true };
    scheduleUi();

    const tries = [];
    let result = null;
    let plan = null;
    for (const candidate of headerPlans(entry)) {
      const r = entry.type === "mp4" ? await probeFile(entry, candidate) : await probeHls(entry, candidate);
      tries.push({ mode: candidate.mode, status: r.step.status, error: r.step.error });
      if (r.ok) {
        result = r;
        plan = candidate;
        break;
      }
      // Un 404/410 no se arregla con headers.
      if (r.step.status === 404 || r.step.status === 410) break;
    }

    entry.probe = {
      pending: false,
      at: now(),
      ok: Boolean(result),
      mode: plan?.mode || "",
      referer: plan?.headers.Referer || "",
      origin: plan?.headers.Origin || "",
      tries,
      info: result?.info || null,
    };
    entry.verdict = probeVerdict(entry);
    scheduleUi();
    log(`[probe] ${entry.verdict.label} · ${entry.host} · ${entry.verdict.why}`);
  }

  // ── Veredicto ─────────────────────────────────────────────────
  // level: 3 apto · 2 apto con Referer · 1 verificar en la VM · 0 no apto · -1 sin probar
  function staticVerdict(entry) {
    if (entry.type === "embed") return { level: -1, label: "embed", why: "página del player, no el video" };
    if (entry.type === "segment") return { level: -1, label: "segmento", why: "pieza suelta de un stream" };
    if (entry.type === "dash") return { level: 0, label: "no apto", why: "DASH: Kinora reproduce HLS o MP4" };
    return { level: -1, label: "sin probar", why: "pulsa Probar" };
  }

  function probeVerdict(entry) {
    const p = entry.probe;
    const h = entry.hints;
    if (!p?.ok) {
      const last = p?.tries?.[p.tries.length - 1];
      return { level: 0, label: "no apto", why: last ? `falla (${last.status || last.error})` : "sin respuesta" };
    }
    const i = p.info || {};
    if (p.mode === "cookies") return { level: 0, label: "no apto", why: "solo funciona con tus cookies" };
    if (i.drm) return { level: 0, label: "no apto", why: "DRM" };
    if (i.decoy) return { level: 0, label: "no apto", why: "playlist señuelo (1-2 segmentos cortos)" };
    if (i.segment === "ts_disfrazado") {
      return { level: 0, label: "no apto", why: "segmentos disfrazados de imagen (el proxy no los limpia)" };
    }
    if (i.segment && !["ts", "fmp4", "webm"].includes(i.segment)) {
      return { level: 0, label: "no apto", why: `el segmento no es video (${i.segment})` };
    }
    const notes = [];
    if (i.key === "AES-128") notes.push("AES-128 (el proxy lo maneja)");
    if (entry.type === "mp4" && !i.ranges) notes.push("sin Range: no se podrá adelantar");
    let level = p.mode === "sin headers" ? 3 : 2;
    if (h.ip_in_url) {
      level = 1;
      notes.unshift(`IP en el enlace (${h.ip_in_url}): casi seguro ligado a tu IP`);
    }
    if (h.ttl_s !== null && h.ttl_s < MIN_TTL_OK_S) {
      level = Math.min(level, 1);
      notes.unshift(`caduca en ${Math.max(0, Math.round(h.ttl_s / 60))} min: hay que resolverlo al reproducir`);
    } else if (h.session && level > 1) {
      notes.push("token en la URL: confirma desde la VM");
    }
    const label = level === 3 ? "apto" : level === 2 ? "apto con Referer" : "verificar en VM";
    const why = [p.mode === "sin headers" ? "sin cookies ni headers" : `sin cookies, ${p.mode}`, ...notes].join(" · ");
    return { level, label, why };
  }

  function pumpProbeQueue() {
    while (store.probeActive < PROBE_CONCURRENCY && store.probeQueue.length) {
      const key = store.probeQueue.shift();
      store.probeActive++;
      store.probing = true;
      probeOne(key)
        .catch((err) => log(`[probe] error ${err?.message || err}`))
        .finally(() => {
          store.probeActive--;
          if (!store.probeQueue.length && !store.probeActive) {
            store.probing = false;
            notify("Prueba terminada");
          }
          scheduleUi();
          pumpProbeQueue();
        });
    }
  }

  function enqueueProbe(keys) {
    for (const key of keys) {
      const e = found.get(key);
      if (!e || !["hls", "live", "mp4"].includes(e.type) || store.probeQueue.includes(key)) continue;
      store.probeQueue.push(key);
    }
    pumpProbeQueue();
  }

  function probeTop() {
    const list = sortedEntries()
      .filter((e) => ["hls", "live", "mp4"].includes(e.type) && !e.probe)
      .slice(0, AUTO_PROBE_TOP)
      .map((e) => e.url);
    if (!list.length) return notify("No hay streams nuevos para probar");
    notify(`Probando ${list.length} enlaces como la VM…`);
    enqueueProbe(list);
  }

  // ── Orden y agrupación ───────────────────────────────────────
  const TYPE_RANK = { hls: 0, live: 1, mp4: 2, dash: 3, embed: 4, segment: 5 };

  function sortedEntries() {
    return [...found.values()].sort(
      (a, b) =>
        (b.verdict?.level ?? -1) - (a.verdict?.level ?? -1) ||
        (TYPE_RANK[a.type] ?? 9) - (TYPE_RANK[b.type] ?? 9) ||
        b.hits - a.hits
    );
  }

  function providers() {
    const groups = new Map();
    for (const e of found.values()) {
      if (!["hls", "live", "mp4", "dash"].includes(e.type)) continue;
      const key = e.embedHost || e.host;
      const g = groups.get(key) || { embedHost: key, streams: [], best: null, cdnHosts: new Set() };
      g.streams.push(e);
      g.cdnHosts.add(e.host);
      if (!g.best || (e.verdict?.level ?? -1) > (g.best.verdict?.level ?? -1)) g.best = e;
      groups.set(key, g);
    }
    return [...groups.values()].sort((a, b) => (b.best.verdict?.level ?? -1) - (a.best.verdict?.level ?? -1));
  }

  // Línea lista para streams/hls_local.py cuando hace falta Referer.
  function refererLine(e) {
    if (!e.probe?.referer) return "";
    const suffix = e.host.split(".").slice(-2).join(".");
    return `("${suffix}", "${e.probe.referer}"),`;
  }

  // ── Exportar ──────────────────────────────────────────────────
  function vmItems() {
    return sortedEntries()
      .filter((e) => (e.verdict?.level ?? -1) >= 1)
      .slice(0, 20)
      .map((e) => ({
        url: e.url,
        type: e.type,
        referer: e.probe?.referer || "",
        origin: e.probe?.origin || "",
        embed: e.embedHost,
        found_in: e.foundIn,
        browser_verdict: e.verdict.label,
      }));
  }

  function buildReport() {
    const entries = sortedEntries();
    return {
      schema: "kinora.stream-scrape.v2",
      version: VERSION,
      scrapedAt: now(),
      page: location.href,
      title: document.title || "",
      providers: providers().map((g) => ({
        embedHost: g.embedHost,
        verdict: g.best.verdict,
        cdnHosts: [...g.cdnHosts],
        refererLine: refererLine(g.best),
        best: g.best.url,
      })),
      vm_candidates: vmItems(),
      streams: entries.filter((e) => ["hls", "live", "mp4", "dash"].includes(e.type)),
      embeds: entries.filter((e) => e.type === "embed").map((e) => e.url),
      logs: logs.slice(-60),
    };
  }

  function notify(text) {
    try {
      GM_notification({ title: "Kinora Scraper", text, timeout: 2800 });
    } catch {
      /* ignore */
    }
  }

  function copy(text, msg) {
    try {
      GM_setClipboard(text);
      notify(msg);
    } catch {
      navigator.clipboard?.writeText(text).then(() => notify(msg)).catch(() => {});
    }
  }

  function downloadJson() {
    const report = buildReport();
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const name = `kinora-scrape_${location.hostname}_${Date.now()}.json`;
    const url = URL.createObjectURL(blob);
    try {
      GM_download({ url, name, saveAs: true });
    } catch {
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      a.click();
    }
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }

  function copyForVm() {
    const items = vmItems();
    if (!items.length) return notify("Aún no hay enlaces aptos: pulsa Probar");
    copy(
      JSON.stringify({ schema: "kinora.vm-probe.v1", page: location.href, items }),
      `${items.length} enlaces copiados. En la VM: python3 tools/stream_scraper/probe_stream_urls.py -`
    );
  }

  function copySummary() {
    const lines = [`# Kinora scrape · ${location.href}`, ""];
    for (const g of providers()) {
      const v = g.best.verdict;
      lines.push(`## ${g.embedHost} → ${v.label}`, `   ${v.why}`, `   CDN: ${[...g.cdnHosts].join(", ")}`);
      const ref = refererLine(g.best);
      if (ref) lines.push(`   hls_local._REFERER_BY_SUFFIX: ${ref}`);
      if (g.best.foundIn) lines.push(`   sale de: ${g.best.foundIn}`);
      lines.push(`   ${g.best.url}`, "");
    }
    copy(lines.join("\n"), "Resumen copiado");
  }

  // ── UI ────────────────────────────────────────────────────────
  function scheduleUi() {
    store.dirty = true;
    if (!SHOW_UI || store.uiTimer) return;
    store.uiTimer = setTimeout(() => {
      store.uiTimer = 0;
      if (!store.dirty) return;
      store.dirty = false;
      updateBadge();
      if (store.panelEl?.classList.contains("ks-open")) requestAnimationFrame(renderList);
    }, UI_DEBOUNCE_MS);
  }

  function injectCss() {
    if (document.getElementById("ks-style")) return;
    const s = document.createElement("style");
    s.id = "ks-style";
    s.textContent = `
#ks-badge{position:fixed;z-index:2147483646;right:14px;bottom:14px;background:#0b0f19;color:#e8edf7;border:1px solid #2a3550;border-radius:999px;padding:9px 14px;cursor:pointer;box-shadow:0 8px 28px rgba(0,0,0,.45);font:600 13px/1.2 ui-sans-serif,system-ui,sans-serif;user-select:none}
#ks-badge b{color:#4ade80;margin-left:6px}#ks-badge i{color:#7dd3fc;margin-left:6px;font-style:normal}
#ks-panel{position:fixed;z-index:2147483647;right:14px;bottom:58px;width:min(520px,calc(100vw - 24px));max-height:min(74vh,660px);background:#0b0f19;color:#e8edf7;border:1px solid #2a3550;border-radius:14px;box-shadow:0 16px 48px rgba(0,0,0,.55);display:none;flex-direction:column;overflow:hidden;font:12px/1.4 ui-sans-serif,system-ui,sans-serif;text-align:left}
#ks-panel.ks-open{display:flex}
#ks-panel header{display:flex;align-items:center;justify-content:space-between;padding:10px 12px;border-bottom:1px solid #1e293b}
#ks-panel .ks-row{display:flex;flex-wrap:wrap;gap:6px;padding:8px 10px;border-bottom:1px solid #1e293b}
#ks-panel button{all:unset;box-sizing:border-box;background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:8px;padding:5px 10px;font-size:12px;cursor:pointer}
#ks-panel button:hover{border-color:#64748b}
#ks-panel button.primary{background:#0369a1;border-color:#0284c7}
#ks-panel button.good{background:#14532d;border-color:#16a34a}
#ks-panel button.on{background:#334155;border-color:#94a3b8}
#ks-list{overflow:auto;padding:8px;flex:1;scrollbar-width:thin;scrollbar-color:#334155 transparent}
#ks-list .ks-item{border:1px solid #1e293b;border-left-width:3px;border-radius:8px;padding:7px 8px;margin-bottom:6px;background:#111827;word-break:break-all;font-size:11px}
#ks-list .lv3{border-left-color:#22c55e}#ks-list .lv2{border-left-color:#84cc16}#ks-list .lv1{border-left-color:#f59e0b}#ks-list .lv0{border-left-color:#ef4444;opacity:.75}
#ks-list a{color:#7dd3fc;text-decoration:none}
#ks-list .ks-meta{color:#94a3b8;font-size:10px;margin-top:3px}
#ks-list .ks-why{color:#cbd5e1;margin:3px 0}
#ks-list code{color:#fde68a;font-size:10px}
#ks-list .ks-empty{color:#94a3b8;padding:14px;text-align:center}
.ks-tag{display:inline-block;font-size:10px;font-weight:700;padding:1px 7px;border-radius:999px;margin-right:6px;text-transform:uppercase}
.ks-t-hls,.ks-t-live{background:#14532d;color:#bbf7d0}.ks-t-mp4{background:#1e3a8a;color:#bfdbfe}.ks-t-dash{background:#4c1d95;color:#ddd6fe}.ks-t-embed{background:#7c2d12;color:#fed7aa}.ks-t-segment{background:#374151;color:#d1d5db}
.ks-v3{background:#166534;color:#dcfce7}.ks-v2{background:#3f6212;color:#ecfccb}.ks-v1{background:#92400e;color:#fef3c7}.ks-v0{background:#7f1d1d;color:#fee2e2}.ks-v-1{background:#334155;color:#e2e8f0}
#ks-list .ks-mini{margin-left:6px;padding:1px 7px;font-size:10px}
`;
    (document.head || document.documentElement).appendChild(s);
  }

  function updateBadge() {
    const el = store.badgeEl;
    if (!el) return;
    let streams = 0;
    let good = 0;
    for (const e of found.values()) {
      if (["hls", "live", "mp4"].includes(e.type)) streams++;
      if ((e.verdict?.level ?? -1) >= 2) good++;
    }
    el.innerHTML = `Kinora scrape<i>${streams}</i>${good ? `<b>✓${good}</b>` : ""}${store.probing ? "<i>…</i>" : ""}`;
  }

  function verdictTag(v) {
    return `<span class="ks-tag ks-v${v?.level ?? -1}">${esc(v?.label || "sin probar")}</span>`;
  }

  function streamHtml(e) {
    const v = e.verdict || {};
    const i = e.probe?.info || {};
    const meta = [
      e.host,
      e.embedHost && e.embedHost !== e.host ? `player ${e.embedHost}` : "",
      e.source,
      `hits ${e.hits}`,
      i.master ? `master ${i.variants}v` : "",
      i.duration_s ? `${Math.round(i.duration_s / 60)} min` : "",
      i.segment ? `seg ${i.segment}` : "",
    ].filter(Boolean);
    const probeBtn = ["hls", "live", "mp4"].includes(e.type)
      ? `<button type="button" class="ks-mini" data-probe="${esc(e.url)}">${e.probe?.pending ? "…" : "Probar"}</button>`
      : "";
    const ref = refererLine(e);
    return `<div class="ks-item lv${v.level ?? -1}">
      <span class="ks-tag ks-t-${esc(e.type)}">${esc(e.type)}</span>${verdictTag(v)}${probeBtn}
      <div class="ks-why">${esc(e.probe?.pending ? "probando…" : v.why || "")}</div>
      <a href="${esc(e.url)}" target="_blank" rel="noreferrer noopener">${esc(e.url)}</a>
      ${ref ? `<div class="ks-meta">hls_local: <code>${esc(ref)}</code></div>` : ""}
      ${e.foundIn ? `<div class="ks-meta">sale de: ${esc(e.foundIn.slice(0, 180))}</div>` : ""}
      <div class="ks-meta">${esc(meta.join(" · "))}</div>
    </div>`;
  }

  function providerHtml(g) {
    const e = g.best;
    const v = e.verdict || {};
    return `<div class="ks-item lv${v.level ?? -1}">
      <strong>${esc(g.embedHost)}</strong> ${verdictTag(v)}
      <div class="ks-why">${esc(v.why || "")}</div>
      <div class="ks-meta">CDN: ${esc([...g.cdnHosts].join(", "))} · ${g.streams.length} enlace(s)</div>
      ${refererLine(e) ? `<div class="ks-meta">hls_local: <code>${esc(refererLine(e))}</code></div>` : ""}
      ${e.foundIn ? `<div class="ks-meta">sale de: ${esc(e.foundIn.slice(0, 180))}</div>` : ""}
    </div>`;
  }

  function renderList() {
    const panel = store.panelEl;
    const box = panel?.querySelector("#ks-list");
    if (!box) return;
    panel.querySelectorAll("[data-tab]").forEach((b) => b.classList.toggle("on", b.dataset.tab === store.tab));
    let html = "";
    if (store.tab === "providers") {
      html = providers().map(providerHtml).join("");
    } else if (store.tab === "streams") {
      html = sortedEntries().slice(0, MAX_LIST_RENDER).map(streamHtml).join("");
    } else {
      html = logs.slice().reverse().map((l) => `<div class="ks-meta">${esc(l.ts.slice(11, 19))} ${esc(l.msg)}</div>`).join("");
    }
    box.innerHTML = html || '<div class="ks-empty">Nada todavía. Dale play al video en la página.</div>';
  }

  function ensureUi() {
    if (!SHOW_UI || store.uiReady || !document.body) return;
    injectCss();
    const badge = document.createElement("div");
    badge.id = "ks-badge";
    badge.addEventListener("click", () => {
      store.panelEl?.classList.toggle("ks-open");
      if (store.panelEl?.classList.contains("ks-open")) renderList();
    });
    const panel = document.createElement("div");
    panel.id = "ks-panel";
    panel.innerHTML = `
      <header><strong>Kinora Stream Scraper ${VERSION}</strong><span style="color:#64748b;font-size:11px">¿le sirve a la VM?</span></header>
      <div class="ks-row">
        <button type="button" class="good" data-act="probe">Probar</button>
        <button type="button" class="primary" data-act="vm">Copiar para VM</button>
        <button type="button" data-act="copy">Resumen</button>
        <button type="button" data-act="json">JSON</button>
        <button type="button" data-act="clear">Limpiar</button>
      </div>
      <div class="ks-row">
        <button type="button" data-tab="providers">Providers</button>
        <button type="button" data-tab="streams">Enlaces</button>
        <button type="button" data-tab="log">Log</button>
      </div>
      <div id="ks-list"></div>`;
    panel.addEventListener("click", (ev) => {
      const t = ev.target;
      const act = t?.getAttribute?.("data-act");
      const tab = t?.getAttribute?.("data-tab");
      const one = t?.getAttribute?.("data-probe");
      if (tab) {
        store.tab = tab;
        renderList();
      }
      if (one) enqueueProbe([one]);
      if (act === "probe") probeTop();
      if (act === "vm") copyForVm();
      if (act === "copy") copySummary();
      if (act === "json") downloadJson();
      if (act === "clear") {
        found.clear();
        logs.length = 0;
        store.probeQueue.length = 0;
        scheduleUi();
        renderList();
      }
    });
    document.body.appendChild(badge);
    document.body.appendChild(panel);
    store.badgeEl = badge;
    store.panelEl = panel;
    store.uiReady = true;
    updateBadge();
  }

  function boot() {
    ensureUi();
    scanDom(document);
    try {
      watchDom();
    } catch {
      /* ignore */
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
  setTimeout(ensureUi, 1500);
})();
