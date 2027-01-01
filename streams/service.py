"""
Orquestador híbrido de streams.

1. Cadena de providers (paralela, con validación).
2. Entrega por fuente: directa si el host la admite y, si no, por proxy.
3. Hosts que exigen Referer → siempre proxy (direct=False).
4. Caché corta por (id, media, lang).
5. Fallback automático solo entre latino y castellano.
"""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, TimeoutError, wait
import json
import os
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlparse

from streams import cancel, host_headers, provider_metrics, quality, tmdb_metadata
from streams.audio import ORIGINAL, SPANISH, SUBTITLE_LANGS, fallback_for, family, original_language
from streams.iframes import iframe_fallbacks
from streams.referers import referer_for
from streams.signing import proxy_url
from streams.stream_type import stream_type_for
from streams.subtitles import search_subs
from streams.validate import validate_candidates, is_bad_stream_url

try:
    from streams.registry import PROVIDER_DOWN, provider_budget_seconds, resolve_with_chain
except Exception as _e:  # noqa: BLE001
    raise RuntimeError(f"No se pudo importar resolve_with_chain: {_e}") from _e

try:
    from streams.registry import AUDIO_LANGS, normalize_audio_lang
except Exception:
    # Registry sin Fase 3 todavía: no tumbar /api/stream
    AUDIO_LANGS = [
        {"code": "es-MX", "label_es": "Español (Latino)", "label_en": "Spanish (Latin)"},
        {"code": "es-ES", "label_es": "Español (Castellano)", "label_en": "Spanish (Spain)"},
        {"code": "en", "label_es": "English", "label_en": "English"},
        {"code": "fr", "label_es": "Français", "label_en": "French"},
        {"code": "pt-BR", "label_es": "Português (Brasil)", "label_en": "Portuguese (Brazil)"},
    ]

    def normalize_audio_lang(lang):  # type: ignore
        s = (lang or "es-MX").strip().lower().replace("_", "-")
        if s.startswith("en"):
            return "en"
        if s in ("es-es", "castellano"):
            return "es-ES"
        if s.startswith("fr"):
            return "fr"
        if s.startswith("pt"):
            return "pt-BR"
        # Cadena legacy solo conoce "es" | "en"
        return "es"

# Solo permitir entrega directa en hosts comprobados con DIRECT_HOST_SUFFIXES.
_DEFAULT_DIRECT: Tuple[str, ...] = ()

_REFERER_REQUIRED = (
    "voe.sx",
    "voe-unblock",
    "vidhide",
    "vidhidepro",
    "streamwish",
    "streamtape",
    "dood",
    "doodstream",
    "mixdrop",
    "mxcontent.net",
    "mxdrop",
    "mixdrp",
    "mixdroop",
    "m1xdrop",
    "miixdrop",
    "savefiles",
    "streamhls",
    "hexload",
    "hexupload",
    "filemoon",
    "q2f77zys",
    "luluvdo",
    "lulustream",
    "luplaylu",
    "lplaygo",
    "netu",
    "hqq",
    "mp4upload",
    "vmpx.online",
    "supercdn.ws",
    # Pobreflix (watchplay.shop): 403 con cualquier otro Referer.
    "hclod.qzz.io",
)

_WORKER_BASE = (os.environ.get("STREAM_WORKER_BASE") or "").rstrip("/")
_SIGN_TTL = int(os.environ.get("STREAM_SIGN_TTL", "21600"))
_CACHE_TTL = int(os.environ.get("STREAM_CACHE_TTL", "1200"))  # 15–30 min para links (caducan)
_TIMEOUT_MESSAGE = "La búsqueda de fuentes tardó demasiado. Inténtalo de nuevo."
_TRACE_ID = re.compile(r"[0-9a-f]{16}")

_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_cache_lock = threading.Lock()
# Enlaces vivos de cada título, uno por proveedor: «Buscar otro proveedor» sale de aquí.
_alternates: Dict[str, Dict[str, Tuple[float, Dict[str, Any]]]] = {}

# Coalesce: si play y prefetch piden el mismo key, solo 1 resolve real
_inflight: Dict[str, threading.Event] = {}
_inflight_lock = threading.Lock()
# Búsquedas reales en marcha (sin las que salen de la caché). Va en el registro
# como `active` para saber si hace falta un tope global.
_active = 0
_active_lock = threading.Lock()
_PREFETCH_WORKERS = max(1, int(os.environ.get("STREAM_PREFETCH_WORKERS", "1")))
_PREFETCH_POOL = ThreadPoolExecutor(max_workers=_PREFETCH_WORKERS)
_SPANISH_RACE_WORKERS = 4
_SPANISH_RACE_POOL = ThreadPoolExecutor(max_workers=_SPANISH_RACE_WORKERS, thread_name_prefix="audio-chain")
_SPANISH_RACE_SLOTS = threading.BoundedSemaphore(_SPANISH_RACE_WORKERS)
_PREFETCH_PENDING = set()
_PREFETCH_LOCK = threading.Lock()
_PREFETCH_LIMIT = max(_PREFETCH_WORKERS, int(os.environ.get("STREAM_PREFETCH_PENDING", "8")))

# Mapeo 24h (media, id) → provider ganador
_PROVIDER_MAP: Dict[Tuple[str, str], Tuple[float, str]] = {}
_PROVIDER_MAP_LOCK = threading.Lock()
_PROVIDER_MAP_TTL = 86400  # 24 horas


_MAX_PROVIDER_MAP_SIZE = 2000


def _touch(cache: Dict, key) -> None:
    """Lo recién usado pasa al final: al llenarse sale lo que nadie pide."""
    cache[key] = cache.pop(key)


def _store(cache: Dict, key, value, limit: int) -> None:
    cache.pop(key, None)
    while len(cache) >= limit:
        del cache[next(iter(cache))]
    cache[key] = value


def _get_mapped_provider(media: str, cid: str) -> Optional[str]:
    with _PROVIDER_MAP_LOCK:
        hit = _PROVIDER_MAP.get((media, cid))
        if not hit:
            return None
        exp, prov = hit
        if time.time() > exp:
            _PROVIDER_MAP.pop((media, cid), None)
            return None
        _touch(_PROVIDER_MAP, (media, cid))
        return prov


def _set_mapped_provider(media: str, cid: str, prov: str) -> None:
    if not prov:
        return
    with _PROVIDER_MAP_LOCK:
        _store(_PROVIDER_MAP, (media, cid), (time.time() + _PROVIDER_MAP_TTL, prov), _MAX_PROVIDER_MAP_SIZE)


def _direct_suffixes() -> tuple:
    extra = (os.environ.get("DIRECT_HOST_SUFFIXES") or "").strip()
    parts = [p.strip().lower() for p in extra.split(",") if p.strip()]
    return tuple(_DEFAULT_DIRECT) + tuple(parts)


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def _is_direct_host(url: str) -> bool:
    h = _host(url)
    if not h:
        return False
    for suf in _direct_suffixes():
        if h == suf or h.endswith("." + suf):
            return True
    return False


# Familia StreamWish / Filemoon / Lulu: el CDN rota de dominio por título
# (learnspanishonline.site, tnmr.org, infrastructureportal.site, fsvid.lol…),
# exige el Referer del portal que lo embebe y contesta con
# `Access-Control-Allow-Origin: <ese portal>`, nunca con `*`. El navegador en
# kinora.com.co no puede leerlo: marcarlo directo gastaba un intento largo
# (hls.js reintenta el manifiesto ~70 s) y, cuando por fin caía al proxy, la
# ventana de activación del permiso ya había vencido → "No pudimos reproducir
# el video". Se reconoce por la forma del path, que es la de ese hoster.
_HOSTER_CDN_PATH = re.compile(r"/hls[2-9]/", re.IGNORECASE)


def _referer_locked_cdn(url: str) -> bool:
    try:
        parts = urlparse(url)
    except ValueError:
        return False
    path = (parts.path or "").lower()
    query = (parts.query or "").lower()
    if _HOSTER_CDN_PATH.search(path):
        return True
    if path.endswith(("/master.txt", "/index.txt")):
        return True
    if ".urlset" in path:
        return True
    return "master" in path and re.search(r"(?:^|&)(?:t|token|expires)=", query) is not None


def _needs_referer_proxy(url: str) -> bool:
    h = _host(url)
    return any(x in h for x in _REFERER_REQUIRED) or _referer_locked_cdn(url)


def direct_playback_allowed(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username is not None or parsed.port not in (None, 443):
            return False
    except ValueError:
        return False
    return _is_direct_host(url) and not _needs_referer_proxy(url)


def direct_delivery_allowed(url: str) -> bool:
    """¿Puede el navegador intentar esta fuente sin pasar por el proxy?

    Solo se descartan los hosters que exigen su propio Referer/CORS (streamwish,
    voe, filemoon…): con el Referer del portal el CDN responde, pero el navegador
    no puede leer el video. El resto se intenta directo y el player cae al proxy
    de esa misma fuente si el navegador lo rechaza.
    """
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username is not None or parsed.port not in (None, 443):
            return False
        if not parsed.hostname:
            return False
    except ValueError:
        return False
    return not _needs_referer_proxy(url)


def _annotate(
    url: str,
    stream_type: Optional[str],
    ref: str,
    *,
    force_proxy: bool = False,
    headers: Optional[Dict[str, str]] = None,
) -> Optional[Dict[str, Any]]:
    st = stream_type_for(url, stream_type)
    ref = referer_for(url, ref)
    # Una fuente con cabeceras propias (p. ej. X-XVS-Playback de Vimeos) debe
    # salir por el proxy: el navegador no puede añadir esa cabecera al CDN.
    source_headers = {k: v for k, v in (headers or {}).items() if isinstance(k, str) and isinstance(v, str) and v} if isinstance(headers, dict) else {}
    direct = not source_headers and not force_proxy and direct_playback_allowed(url)
    item: Dict[str, Any] = {
        "url": url,
        "type": st,
        "direct": bool(direct),
        "ref": ref or "",
    }
    if source_headers:
        item["headers"] = source_headers
    if not direct:
        try:
            item["proxy_url"] = proxy_url(url, ref=ref or "", worker_base=_WORKER_BASE)
        except Exception as exc:
            # Un stream sin proxy utilizable se descarta; antes se devolvía
            # /api/hls?u=error y el player fallaba con un 403.
            print(f"[stream] proxy_url fail, discarding: {exc}", flush=True)
            return None
    else:
        item["proxy_url"] = None
    return item


# Parámetros de query que indican token volátil (caduca y ata a IP/sesión).
_VOLATILE_PARAMS = {
    "t", "token", "expires", "expire", "exp", "sig", "signature", "hmac",
    "hash", "hdnts", "policy", "key-pair-id", "auth_key", "wmsauthsign",
}


def _is_volatile(url: str) -> bool:
    try:
        q = urlparse(url).query
    except Exception:
        return False
    for k, _v in parse_qsl(q, keep_blank_values=True):
        if k.lower() in _VOLATILE_PARAMS:
            return True
    return False


def _dedupe_key(url: str) -> str:
    try:
        p = urlparse(url)
        return f"{p.scheme}://{p.netloc.lower()}{p.path}"
    except Exception:
        return url


def _cache_key(media: str, cid: str, lang: str, season: int, episode: int, *, direct=False) -> str:
    mode = "|direct" if direct else ""
    return f"{media}|{cid}|{lang}|{season}|{episode}{mode}"


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    with _cache_lock:
        hit = _cache.get(key)
        if not hit:
            return None
        exp, payload = hit
        if time.time() > exp:
            _cache.pop(key, None)
            return None
        _touch(_cache, key)
        return dict(payload)


def _cache_drop_failed(key: str, failed: List[str]) -> None:
    """Quita el enlace guardado si es de un proveedor que acaba de fallar al reproducir."""
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[1].get("provider") in failed:
            del _cache[key]
        for name in failed:
            _alternates.get(key, {}).pop(name, None)


def _alternate_set(key: str, payload: Dict[str, Any], ttl: float) -> None:
    """Recuerda el enlace de un proveedor. Solo los del audio pedido: una reserva no le gana a una búsqueda."""
    provider = payload.get("provider")
    if (not payload.get("ok") or not provider or payload.get("lang_mismatch") or payload.get("lang_fallback")
            # El último recurso por http tampoco se adelanta a una búsqueda de verdad.
            or not payload["streams"][0]["url"].startswith("https://")):
        return
    with _cache_lock:
        known = dict(_alternates.get(key) or {})
        known[provider] = (time.time() + ttl, dict(payload))
        _store(_alternates, key, known, _MAX_CACHE_SIZE)


def _alternates_get(key: str, excluded: List[str]) -> List[Dict[str, Any]]:
    """Enlaces guardados de otros proveedores, el de más calidad primero."""
    now = time.time()
    with _cache_lock:
        live = [dict(payload) for name, (until, payload) in (_alternates.get(key) or {}).items()
                if until > now and name not in excluded]
    from streams.registry import _NO_SEEK_PROVIDERS

    return sorted(live, reverse=True, key=lambda payload: (
        payload["provider"] not in _NO_SEEK_PROVIDERS, quality.rank(payload["streams"][0].get("height")),
    ))


_MAX_CACHE_SIZE = 1000


def _link_ttl(streams: List[Dict[str, Any]]) -> float:
    """Un token volátil (?t=/?expires=) caduca pronto: no se guarda 20 min."""
    return min(_CACHE_TTL, 90) if any(_is_volatile(s.get("url") or "") for s in streams) else _CACHE_TTL


def _inflight_done(key: str) -> None:
    with _inflight_lock:
        ev = _inflight.pop(key, None)
    if ev is not None:
        ev.set()


def _cache_set(key: str, payload: Dict[str, Any], ttl: Optional[float] = None) -> None:
    with _cache_lock:
        expires = time.time() + (ttl if ttl is not None else _CACHE_TTL)
        _store(_cache, key, (expires, dict(payload)), _MAX_CACHE_SIZE)


def resolve_stream(
    *,
    media: str,
    tmdb_id: str,
    lang: str = "es-MX",
    season: int = 1,
    episode: int = 1,
    imdb_id: Optional[str] = None,
    prefer: Optional[str] = None,
    force_proxy: bool = False,
    skip_cache: bool = False,
    exclude: Optional[List[str]] = None,
    trace_id: Optional[str] = None,
    origin: str = "play",
    race=None,
    accept_url=None,
) -> Dict[str, Any]:
    started = time.monotonic()
    media_raw = (media or "").lower().strip()
    kind = "tv" if media_raw in ("tv", "serie", "series", "anime") else "movie"
    cid = str(tmdb_id or "").strip()
    lang = normalize_audio_lang(lang)
    log = {
        "trace": trace_id if isinstance(trace_id, str) and _TRACE_ID.fullmatch(trace_id) else None,
        "origin": origin if origin in ("play", "retry", "switch", "prefetch") else "play",
        "media": kind,
        "id": cid if re.fullmatch(r"[0-9]{1,20}", cid) else None,
        "season": season if isinstance(season, int) else None,
        "episode": episode if isinstance(episode, int) else None,
        "lang": lang,
        "chains": [],
        "resolution": "lookup",
    }
    result = None
    try:
        budget = provider_budget_seconds()
        if origin == "prefetch":
            budget = min(budget, 18.0)
        result = _resolve_stream(
            media=kind, cid=cid, lang=lang, season=season, episode=episode,
            imdb_id=imdb_id, prefer=prefer, force_proxy=force_proxy, skip_cache=skip_cache,
            exclude=exclude, is_anime_hint=media_raw == "anime",
            deadline=started + budget, log=log, race=race, accept_url=accept_url,
        )
        return result
    finally:
        status = "error"
        if result is not None:
            status = "ok" if result.get("ok") else {
                "provider_timeout": "timeout",
                "missing_tmdb_id": "missing_id",
                "resolve_exception": "error",
            }.get(result.get("error"), "unavailable")
        log.update(
            outcome=status,
            duration_ms=round((time.monotonic() - started) * 1000),
            reason=result.get("error") if result and not result.get("ok") else None,
            provider=result.get("provider") if result and result.get("ok") else None,
            served_lang=result.get("lang") if result and result.get("ok") else None,
            height=result.get("height") if result and result.get("ok") else None,
        )
        # Respuesta progresiva: si ya salió una fuente "primary" y lo que falló
        # fue la búsqueda del respaldo, el usuario sí recibió video.
        primary = getattr(race, "primary_provider", None) if race is not None else None
        if primary and status == "ok":
            log.update(provider=primary, height=getattr(race, "primary_height", None) or 0)
        if primary and status != "ok":
            log.update(
                outcome="ok", provider=primary, served_lang=race.primary_lang,
                reason=None, backup_reason=log["reason"],
            )
        provider_metrics.record_lookup(log["duration_ms"])
        sys.stdout.write("[stream] lookup " + json.dumps(log, separators=(",", ":")) + "\n")
        sys.stdout.flush()


def _timeout_result(lang: str) -> Dict[str, Any]:
    return {
        "ok": False,
        "error": "provider_timeout",
        "error_class": PROVIDER_DOWN,
        "error_lang": lang,
        "lang": lang,
        "requested_lang": lang,
        "available_langs": list(AUDIO_LANGS),
        "streams": [],
        "message": _TIMEOUT_MESSAGE,
        "cached": False,
    }


def _chain_found(result: dict) -> bool:
    return bool(result.get("stream_url") or result.get("candidates"))


def _spanish_race(run, primary: str, sibling: str, prefer: Optional[str], deadline: float, race=None) -> tuple:
    """Da ventaja al audio solicitado, con una alternativa de capacidad acotada.

    `sibling` es la cadena de reserva que permite `audio.fallback_for`.
    """
    delay = float(os.environ.get("STREAM_ES_HEDGE_SEC", "2.5"))
    # Con subtítulos en vez de doblaje se espera más: el doblaje, si existe, manda.
    grace = max(0.0, float(
        os.environ.get("STREAM_ES_PREFERRED_GRACE_SEC", "3") if sibling in SPANISH
        else os.environ.get("STREAM_SUBTITLED_GRACE_SEC", "8")
    ))

    def sibling_preference(raw):
        if sibling == "es-ES" and any(
            trial.get("source") == "seriesgod" and trial.get("error") == "seriesgod_no_option"
            for trial in (raw.get("tried") or ())
        ):
            return "seriesgod"
        return None

    reserved = 0
    if delay >= 0:
        for _ in range(2):
            if _SPANISH_RACE_SLOTS.acquire(blocking=False):
                reserved += 1
    if reserved != 2:
        for _ in range(reserved):
            _SPANISH_RACE_SLOTS.release()
        raw = run(primary, prefer)
        alternate = {}
        if not _chain_found(raw) and time.monotonic() < deadline:
            alternate = run(sibling, sibling_preference(raw), secondary=True)
        return raw, alternate

    token = cancel.Token(deadline)
    futures = []

    def submit(language, preferred=None, secondary=False):
        future = _SPANISH_RACE_POOL.submit(run, language, preferred, token, secondary)
        futures.append(future)
        future.add_done_callback(lambda _: _SPANISH_RACE_SLOTS.release())
        return future

    def result(future, timeout=None):
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            return {}

    try:
        first = submit(primary, prefer)
        raw = result(first, min(delay, max(0.0, deadline - time.monotonic())))
        if _chain_found(raw) or time.monotonic() >= deadline:
            return raw or {"error": "provider_timeout", "error_class": PROVIDER_DOWN}, {}

        if race is not None and race.hosts:
            raw = result(first, max(0.0, deadline - time.monotonic()))
            return raw or {"error": "provider_timeout", "error_class": PROVIDER_DOWN}, {}
        second = submit(sibling, sibling_preference(raw), secondary=True)
        finished, _ = wait(
            (first, second), timeout=max(0.0, deadline - time.monotonic()), return_when=FIRST_COMPLETED,
        )
        remaining = max(0.0, deadline - time.monotonic())
        if first in finished:
            raw = result(first, 0)
            if _chain_found(raw):
                return raw, {}
            alternate = result(second, remaining)
        else:
            alternate = result(second, 0)
            raw = result(first, min(remaining, grace) if _chain_found(alternate) else remaining)
            if not first.done() and race is not None and race.hosts:
                raw = result(first, max(0.0, deadline - time.monotonic()))
        timeout = {"error": "provider_timeout", "error_class": PROVIDER_DOWN}
        return raw or timeout, alternate or timeout
    finally:
        token.cancel()
        for future in futures:
            future.cancel()
        for _ in range(2 - len(futures)):
            _SPANISH_RACE_SLOTS.release()


def _with_subtitles(raw, lang, original, *, tmdb_id, imdb_id, media, season, episode):
    """El audio original solo vale si es el pedido o si hay subtítulos en ese idioma."""
    want = family(lang)
    if family(original) == want or want in (raw.get("audio_langs") or ()):
        return dict(raw, lang=lang)
    if want in (raw.get("sub_langs") or ()):
        return dict(raw, subs_lang=lang)
    found = search_subs(
        tmdb_id=tmdb_id, imdb_id=imdb_id, media=media, season=season, episode=episode,
        languages=SUBTITLE_LANGS[lang],
    )
    if found.get("subs"):
        return dict(raw, subs_lang=lang, external_subs=True)
    return {"error": "no_stream", "error_class": "no_stream", "tried": raw.get("tried")}


def _embed_players(raw, noted, *, seconds):
    """Hasta tres reproductores embebibles vivos con el audio pedido."""
    found = [
        url for url in (raw.get("iframes") or ()) if isinstance(url, str) and url.startswith("https://")
    ]
    if len(found) < 3 and noted:
        try:
            found += iframe_fallbacks(noted, seconds=seconds)
        except cancel.ChainCancelled:
            pass
    return list(dict.fromkeys(found))[:3]


def _stream_items(urls, raw, *, force_proxy):
    streams = []
    seen = set()
    ref = raw.get("ref_url") or ""
    stype = raw.get("stream_type")
    audio_by_url = raw.get("audio_by_url") or {}
    headers = raw.get("stream_headers") if isinstance(raw.get("stream_headers"), dict) else None
    for url in urls[:8]:
        key = _dedupe_key(url)
        if not key or key in seen:
            continue
        seen.add(key)
        if is_bad_stream_url(url, stype or ""):
            continue
        item = _annotate(
            url, stype, ref, force_proxy=force_proxy,
            headers=headers or host_headers.headers_for(url) or None,
        )
        if item is None:
            continue
        if audio_by_url.get(url):
            item["audio"] = audio_by_url[url]
        if raw.get("codec"):
            item["codec"] = raw["codec"]
        picture = (raw.get("quality_by_url") or {}).get(url) or {}
        if picture.get("height"):
            item["height"] = picture["height"]
        if picture.get("options"):
            item["qualities"] = _quality_options(picture["options"], stype, ref, headers, force_proxy=force_proxy)
        streams.append(item)
    return streams


def _quality_options(options, stype, ref, headers, *, force_proxy):
    """El mismo video en otras calidades, para el menú del reproductor."""
    found = []
    for option in options:
        url = option["url"]
        if is_bad_stream_url(url, stype or ""):
            continue
        item = _annotate(
            url, stype, ref, force_proxy=force_proxy,
            headers=headers or host_headers.headers_for(url) or None,
        )
        # El MPEG-TS no deja adelantar: al cambiar de calidad empezaría desde el principio.
        if item is not None and url.startswith("https://") and item["type"] != "ts":
            found.append(dict(item, height=option["height"]))
    return found


def refresh_direct_backup(provider, params):
    from streams.registry import resolve_backup_provider

    raw = resolve_backup_provider(provider=provider, **params)
    if not raw.get("validated") or raw.get("error"):
        return []
    return _stream_items(raw.get("candidates") or [raw["stream_url"]], raw, force_proxy=False)


def _resolve_stream(
    *,
    media: str,
    cid: str,
    lang: str,
    season: int,
    episode: int,
    imdb_id: Optional[str],
    prefer: Optional[str],
    force_proxy: bool,
    skip_cache: bool,
    exclude: Optional[List[str]],
    is_anime_hint: bool,
    deadline: float,
    log: Dict[str, Any],
    race=None,
    accept_url=None,
) -> Dict[str, Any]:
    global _active

    def _detect_anime(tmdb: str, kind: str) -> bool:
        if is_anime_hint:
            return True
        if kind != "tv":
            return False
        token = cancel.Token(min(deadline, time.monotonic() + 3), parent=cancel.current())
        try:
            data = cancel.carry(tmdb_metadata.details, token=token)(tmdb, kind)
        except cancel.ChainCancelled:
            return False
        return data.get("original_language") == "ja" and any(
            genre.get("id") == 16 for genre in (data.get("genres") or ()) if isinstance(genre, dict)
        )

    # Qué clave usar en CHAINS del registry (nuevo o legacy)
    chain_lang = lang
    try:
        from streams.registry import CHAINS as _CHAINS

        if lang in _CHAINS:
            chain_lang = lang
        elif lang.startswith("es") and "es-MX" in _CHAINS:
            chain_lang = "es-MX" if lang != "es-ES" else ("es-ES" if "es-ES" in _CHAINS else "es-MX")
        elif lang.startswith("es") and "es" in _CHAINS:
            chain_lang = "es"
        elif lang == "en" and "en" in _CHAINS:
            chain_lang = "en"
        elif lang.startswith("fr"):
            chain_lang = "fr" if "fr" in _CHAINS else "en"
        elif lang.startswith("pt"):
            chain_lang = "pt-BR" if "pt-BR" in _CHAINS else ("pt" if "pt" in _CHAINS else "es")
        else:
            chain_lang = "es" if "es" in _CHAINS else next(iter(_CHAINS), "es")
    except Exception:
        chain_lang = "en" if str(lang).startswith("en") else "es"

    if (os.environ.get("STREAM_NO_CACHE") or "").lower() in ("1", "true", "yes") or skip_cache:
        pass  # no limpiar todo el cache; solo saltar lectura abajo
    if not cid:
        return {
            "ok": False,
            "error": "missing_tmdb_id",
            "error_class": "needs_id",
            "streams": [],
            "lang": lang,
            "available_langs": list(AUDIO_LANGS),
        }

    # Sanitizar prefer contra providers conocidos para evitar bypass arbitrario de caché
    valid_prefer = None
    if prefer:
        try:
            from streams.registry import _builtin
            if prefer.lower().strip() in _builtin():
                valid_prefer = prefer.lower().strip()
        except Exception:
            pass

    # Providers ya usados por el reproductor (botón "Cambiar de proveedor").
    # Se validan contra los conocidos para que un token no meta nombres raros.
    excluded: List[str] = []
    if exclude:
        try:
            from streams.registry import _builtin
            known = _builtin()
            for name in exclude:
                clean = str(name or "").lower().strip()
                if clean and clean in known and clean not in excluded:
                    excluded.append(clean)
        except Exception:
            excluded = []
    if excluded:
        # Cada combinación de exclusiones da un resultado distinto: ni leer ni
        # escribir la caché compartida del episodio. Los enlaces por proveedor sí valen.
        skip_cache = True

    effective_prefer = valid_prefer or (_get_mapped_provider(media, cid) if race is None else None)

    ck = _cache_key(media, cid, lang, season, episode, direct=accept_url is not None)
    if excluded and log["origin"] == "retry":
        # No se pudo reproducir: que el siguiente visitante no reciba el mismo
        # enlace. «Cambiar de proveedor» (switch) no borra nada: ahí funcionaba.
        _cache_drop_failed(ck, excluded)
    if excluded and race is None and log["origin"] in ("switch", "retry"):
        known = _alternates_get(ck, excluded)
        if known:
            log["resolution"] = "cache"
            return dict(known[0], cached=True)
    # Un solo líder por clave. Los seguidores esperan dentro de su propio
    # plazo y comprueban la caché antes de ocupar otra plaza de proveedores.
    leader = False
    waited = False
    wait_until = deadline
    while not skip_cache:
        with _inflight_lock:
            cached = _cache_get(ck)
            hit = cached and (not valid_prefer or cached.get("provider") == valid_prefer)
            wait_ev = _inflight.get(ck)
            if not hit and wait_ev is None:
                _inflight[ck] = threading.Event()
                leader = True
                break
        if hit:
            log["resolution"] = "shared_cache" if waited else "cache"
            cached["cached"] = True
            cached.setdefault("available_langs", list(AUDIO_LANGS))
            if race is None or not cached.get("ok") or race.offer(cached):
                return cached
            if race.hosts and cached.get("provider"):
                excluded.append(cached["provider"])
                # El respaldo también puede estar guardado: sin esto se buscaba en cada visita.
                if any(race.offer(known) for known in _alternates_get(ck, excluded)):
                    return cached
            break
        now = time.monotonic()
        if not waited:
            wait_until = min(deadline, now + float(os.environ.get("STREAM_INFLIGHT_WAIT", deadline - now)))
            waited = True
        wait_budget = wait_until - now
        if wait_budget <= 0:
            log["resolution"] = "shared_wait"
            return _timeout_result(lang)
        if race is None and not wait_ev.wait(timeout=wait_budget):
            log["resolution"] = "shared_wait"
            return _timeout_result(lang)
        if race is not None:
            if race.stopped():
                return _timeout_result(lang)
            wait_ev.wait(timeout=min(wait_budget, 0.25))

    with _active_lock:
        _active += 1
        log["active"] = _active
    try:
        if deadline <= time.monotonic():
            return _timeout_result(lang)
        is_anime = _detect_anime(cid, media)
        prefetch = log["origin"] == "prefetch"
        original = "" if prefetch else original_language(cid, media == "tv")
        sibling = fallback_for(chain_lang, original)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return _timeout_result(lang)

        def on_candidate(raw):
            urls = raw.get("candidates") or [raw["stream_url"]]
            streams = _stream_items(urls, raw, force_proxy=force_proxy)
            found = {
                "ok": bool(streams),
                "lang": raw["lang"],
                "requested_lang": lang,
                "available_langs": list(AUDIO_LANGS),
                "provider": raw.get("provider"),
                "lang_mismatch": raw.get("lang_mismatch", False),
                # Un proveedor sin doblaje puede traer el original ya subtitulado.
                "lang_fallback": bool(raw.get("lang_fallback")),
                "subs_lang": raw.get("subs_lang") or "",
                "streams": streams,
            }
            _alternate_set(ck, found, _link_ttl(streams))
            return race.offer(found)

        # Reproductores embebibles que vaya encontrando la cadena del audio pedido.
        embeds: List[str] = []

        def _run_chain(lang_arg: str, prefer_arg=None, token=None, secondary=False):
            log["chains"].append(lang_arg)
            if lang_arg == chain_lang:
                token = cancel.Token(deadline, parent=token or cancel.current(), embeds=embeds)
            try:
                return cancel.carry(resolve_with_chain, token=token)(
                    lang=lang_arg, content_type=media, content_id=cid, is_anime=is_anime,
                    season=season, episode=episode, prefer=prefer_arg, alt_id=imdb_id,
                    exclude=excluded, deadline=deadline, prefetch=prefetch, secondary=secondary,
                    **({"accept_url": accept_url} if accept_url is not None else {}),
                    # El proveedor recordado solo va delante; el pedido a propósito, manda.
                    **({"insist": False} if prefer_arg and not valid_prefer else {}),
                    **({
                        "on_candidate": on_candidate if lang_arg == chain_lang else None,
                        "stopped": race.stopped if lang_arg == chain_lang else lambda: race.finished,
                        "rank": race.rank,
                    } if race is not None else {}),
                )
            except cancel.ChainCancelled:
                return {"error": "provider_timeout", "error_class": PROVIDER_DOWN}
            except Exception:
                return {"error": "resolve_exception", "error_class": "resolve_exception", "lang": lang_arg}

        sibling_cut = False
        if sibling and not prefetch:
            raw, alternate = _spanish_race(_run_chain, chain_lang, sibling, effective_prefer, deadline, race=race)
            if _chain_found(alternate) and not _chain_found(raw) and sibling == ORIGINAL:
                alternate = _with_subtitles(
                    alternate, chain_lang, original, tmdb_id=cid, imdb_id=imdb_id, media=media,
                    season=season, episode=episode,
                )
            if not _chain_found(raw) and _chain_found(alternate):
                raw = dict(
                    alternate, lang=alternate.get("lang") if sibling == ORIGINAL else sibling,
                    lang_fallback=True, requested_lang=lang, sibling_es=sibling in SPANISH,
                    subs_lang=alternate.get("subs_lang") or (chain_lang if sibling == "sub" else ""),
                )
            elif not _chain_found(raw):
                priority = (
                    "provider_timeout", "no_direct_source", "sources_unplayable",
                    "providers_unreachable", "resolve_exception", "no_stream", "no_providers_for_lang",
                )
                for reason in priority:
                    if reason == raw.get("error"):
                        break
                    # La alternativa (castellano ↔ latino) arranca tarde y con menos
                    # plazas: que se corte no desmiente el "no está" del audio pedido.
                    if reason == "provider_timeout" and raw.get("error") == "no_stream":
                        sibling_cut = True  # el mensaje dice "no está", pero no se cachea
                        continue
                    if reason == alternate.get("error"):
                        raw = dict(raw, error=reason, error_class=alternate.get("error_class"),
                                   tried=[*(raw.get("tried") or ()), *(alternate.get("tried") or ())])
                        break
        else:
            raw = _run_chain(chain_lang, effective_prefer)

        ref = raw.get("ref_url") or ""
        stype = raw.get("stream_type")

        candidates = list(raw.get("candidates") or [])
        if raw.get("stream_url") and raw["stream_url"] not in candidates:
            candidates.insert(0, raw["stream_url"])

        # _try_one_provider ya validó el ganador antes de declararlo vencedor.
        # Revalidar aquí en serie costaba ~6 s por candidato (y vidhide da 7 mirrors)
        # además de anular el early-exit de la cadena.
        if raw.get("validated"):
            valid_urls = [u for u in candidates if u]
        elif candidates:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _timeout_result(lang)
            valid_urls = validate_candidates(
                [u for u in candidates if u],
                stream_type=stype or "hls",
                ref=ref,
                timeout=min(6, remaining),
            )
            if not valid_urls and deadline <= time.monotonic():
                return _timeout_result(lang)
        else:
            valid_urls = []

        streams = _stream_items(valid_urls, raw, force_proxy=force_proxy)

        volatile = any(_is_volatile(s.get("url") or "") for s in streams)

        # Mensaje de usuario si no hay stream en el idioma pedido
        _LANG_LABEL = {
            "es": "Latino",
            "es-MX": "Latino",
            "es-ES": "Castellano",
            "en": "Inglés",
            "sub": "Subtitulado",
            "fr": "Francés",
            "pt": "Portugués",
            "pt-BR": "Portugués",
            "ja": "Japonés",
        }
        req_label = _LANG_LABEL.get(str(chain_lang), str(chain_lang))
        user_msg = None
        if not streams:
            # Hubo enlace vivo, pero el archivo era de otra película: decirlo es más
            # útil que fingir que el título no existe en ese idioma.
            if raw.get("error") == "provider_timeout":
                user_msg = _TIMEOUT_MESSAGE
            elif raw.get("error") == "no_providers_for_lang":
                user_msg = f'No hay servidores configurados para "{req_label}".'
            elif raw.get("error") == "providers_unreachable":
                user_msg = "Algunos servidores no respondieron correctamente. Puedes reintentar."
            elif raw.get("error") == "no_direct_source":
                user_msg = f'Las fuentes encontradas no admiten reproducción directa en "{req_label}".'
            elif raw.get("error") == "sources_unplayable":
                user_msg = "No pudimos verificar que las fuentes encontradas sean reproducibles."
            elif raw.get("error") == "resolve_exception":
                user_msg = "La búsqueda de servidores se interrumpió. Puedes reintentar."
            else:
                user_msg = (
                    f'Este contenido no se encuentra en "{req_label}", '
                    f"por favor pruebe con otro idioma"
                )

        tried = raw.get("tried") or []
        err = None if streams else (raw.get("error") or "no_stream_for_lang")
        err_class = None if streams else (raw.get("error_class") or "no_stream_for_lang")
        payload: Dict[str, Any] = {
            "ok": bool(streams),
            "lang": raw.get("lang") or lang,
            "requested_lang": lang,
            "available_langs": list(AUDIO_LANGS),
            "provider": raw.get("provider") if streams else None,
            "stream_type": streams[0]["type"] if streams else stype,
            "height": streams[0].get("height") or 0 if streams else 0,
            "streams": streams,
            "expires_in": _SIGN_TTL,
            "ref_url": ref if streams else "",
            "error": err,
            "error_class": err_class,
            "error_lang": None if streams else lang,
            "message": user_msg,
            "lang_fallback": bool(raw.get("lang_fallback")) if streams else False,
            "sibling_es": bool(raw.get("sibling_es")) if streams else False,
            # Audio original con subtítulos en `subs_lang`; `external_subs`: los pone el player.
            "subs_lang": (raw.get("subs_lang") or "") if streams else "",
            "external_subs": bool(raw.get("external_subs")) if streams else False,
            "lang_mismatch": bool(raw.get("lang_mismatch")) if streams else False,
            "volatile": volatile,
            "tried": tried,
            "worker_base": _WORKER_BASE or None,
            "cached": False,
            # Último recurso: reproductor del hoster en iframe (streams.iframes).
            # Con audio original o del otro español, es la forma de oír el pedido.
            "embeds": [] if prefetch or (streams and not raw.get("lang_fallback")) else _embed_players(
                raw, embeds, seconds=3 if streams else 6,
            ),
        }

        if streams:
            # El último recurso por http no se recuerda: la próxima vez iría el primero.
            if raw.get("provider") and streams[0]["url"].startswith("https://"):
                _set_mapped_provider(media, cid, raw["provider"])
            _alternate_set(ck, payload, _link_ttl(streams))
            if not prefer and not excluded:
                _cache_set(ck, payload, ttl=min(_CACHE_TTL, 90) if raw.get("lang_fallback") else _link_ttl(streams))
        elif (
            not prefetch and not prefer and not excluded and raw.get("error") == "no_stream" and not sibling_cut
            and (race is None or not race.finished)
        ):
            # Caché negativa corta: evita repetir la cadena completa en cada retry.
            _cache_set(ck, payload, ttl=float(os.environ.get("STREAM_NEGATIVE_TTL", "15")))

        return payload
    finally:
        with _active_lock:
            _active -= 1
        if leader:
            _inflight_done(ck)


def prefetch_stream(
    *,
    media: str,
    tmdb_id: str,
    lang: str = "es-MX",
    season: int = 1,
    episode: int = 1,
    imdb_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    accept_url=None,
) -> Dict[str, Any]:
    """Encola resolve en background. Llena la caché para que /api/stream sea instantáneo.

    Returns immediately: {ok, cached|started|inflight}.
    """
    media_raw = (media or "").lower().strip()
    media_n = "tv" if media_raw in ("tv", "serie", "series", "anime") else "movie"
    lang_n = normalize_audio_lang(lang)
    cid = str(tmdb_id or "").strip()
    if not cid:
        return {"ok": False, "error": "missing_tmdb_id", "started": False}
    ck = _cache_key(media_n, cid, lang_n, int(season or 1), int(episode or 1), direct=accept_url is not None)
    if _cache_get(ck):
        return {"ok": True, "cached": True, "started": False, "key": ck}
    with _inflight_lock:
        if ck in _inflight:
            return {"ok": True, "inflight": True, "started": False, "key": ck}

    with _PREFETCH_LOCK:
        if ck in _PREFETCH_PENDING:
            return {"ok": True, "inflight": True, "started": False, "key": ck}
        if len(_PREFETCH_PENDING) >= _PREFETCH_LIMIT:
            return {"ok": True, "started": False, "deferred": True, "key": ck}
        _PREFETCH_PENDING.add(ck)

    def _job():
        try:
            resolve_stream(
                media=media_raw,
                tmdb_id=cid,
                lang=lang_n,
                season=int(season or 1),
                episode=int(episode or 1),
                imdb_id=imdb_id,
                trace_id=trace_id,
                origin="prefetch",
                accept_url=accept_url,
            )
        finally:
            with _PREFETCH_LOCK:
                _PREFETCH_PENDING.discard(ck)

    try:
        _PREFETCH_POOL.submit(_job)
        return {"ok": True, "started": True, "cached": False, "key": ck}
    except Exception as exc:  # noqa: BLE001
        with _PREFETCH_LOCK:
            _PREFETCH_PENDING.discard(ck)
        return {"ok": False, "error": str(exc), "started": False}
