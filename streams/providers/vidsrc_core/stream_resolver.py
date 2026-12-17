"""
VidSrc stream resolver (English path).

Cadena real:
  1. GET vidsrc.sh/vs_src.php → { src: stellar.../embed/...?vs=TOKEN }
  2. GET landing embed → CFG.playerUrl
  3. GET player page → CONFIG { api, apiToken }
  4. GET data.vidsrc.sh/api.php?...&stream_urls&api_token=...
       → data.stream_urls (ChaCha20+WASM) + vs.wasm_url
  5. Descifrar stream_urls con Node/WebAssembly
  6. GET {cdn_origin}/generate.php → host token (JWT)
  7. stream = m3u8 + ?token=JWT

Desde 2026-12 el player de stellar está gateado con Turnstile: `apiToken`
llega vacío y `data.vidsrc.sh/api.php?...&stream_urls` responde 403
`invalid api token` sin resolver el captcha. En ese caso se usa como fallback
`vidsrc.party/api/play/{movie|tv}/...` (la misma fuente que usa vidsrc.win),
que entrega un HLS directo sin captcha desde la VM. Si falla, se prueba
`vidsrc.work/api/scrape` (otro dominio de VidSrc con API abierta que devuelve
MP4 por el proxy de youplex) y stellar queda como último recurso.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode, urljoin, urlparse

from streams import guarded_requests as requests
from streams.cancel import check as _cancel_check

from .constants import BASE_URL, EMBED_MOVIE, EMBED_TV, HTTP_TIMEOUT, VS_SRC

_BROWSER = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_SESSION = requests.Session()
_SESSION.headers.update(_BROWSER)
_TIMEOUT = (8, max(HTTP_TIMEOUT, 30))
_PLAYER_HOST = "https://stellarconductornexus.com"
_VIDSRC_PARTY = "https://vidsrc.party"
_VIDSRC_PARTY_API = _VIDSRC_PARTY + "/api/play"
_VIDSRC_WORK = "https://vidsrc.work"
_VIDSRC_WORK_API = _VIDSRC_WORK + "/api/scrape"
# La familia vidsrc/ythd/hnembed/twoembed comparte el resolver y resuelve en
# paralelo: sin esta caché los cuatro piden a la vez el mismo título a
# vidsrc.party y el origen responde 503 por rate limit. Un candado por título
# serializa la primera petición; los demás leen el resultado recién guardado.
# `_PARTY_LOCK` solo protege los diccionarios, nunca se mantiene durante la red.
_PARTY_CACHE: Dict[Tuple[str, str, int, int], Tuple[float, Optional[Dict[str, Any]]]] = {}
_PARTY_LOCKS: Dict[Tuple[str, str, int, int], threading.Lock] = {}
_PARTY_LOCK = threading.Lock()
_PARTY_TTL = 30.0
_PARTY_FAIL_TTL = 20.0
_WORK_CACHE: Dict[Tuple[str, str, int, int], Tuple[float, Optional[Dict[str, Any]]]] = {}
_WORK_LOCKS: Dict[Tuple[str, str, int, int], threading.Lock] = {}
_WORK_LOCK = threading.Lock()
_WORK_TTL = 30.0
_WORK_FAIL_TTL = 20.0
_MISS = object()


def _unique(items: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for x in items:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


# Mirrors de vs_src (misma familia stellar / token vs=)
# ythd.org = backend de cineb.st server 4; mismo JSON {src: stellar…?vs=}
# Dic-2026: todos los mirrors oficiales que responden JSON (verificados desde la VM)
# firman un token vs= que stellar acepta con el Referer de su propio dominio.
_VS_SRC_MIRRORS = (
    "https://ythd.org/vs_src.php",  # cineb / ythd (verificado 2026-11)
    VS_SRC,  # vidsrc.sh
    "https://hnembed.cc/vs_src.php",  # hnembed
    "https://vidsrc2.ru/vs_src.php",
    "https://vidsrc.ir/vs_src.php",
    "https://vsembed.ru/vs_src.php",
    "https://vsembed.su/vs_src.php",
    "https://vidsrc.app/vs_src.php",
    "https://vidsrc.io/vs_src.php",
    "https://vidsrc.tw/vs_src.php",
)


def _vs_src(
    content_type: str, content_id: str, season: int = 1, episode: int = 1
) -> Optional[Tuple[str, str]]:
    """Devuelve (embed, referer del mirror que firmó el token).

    El landing de stellar solo acepta el Referer del mirror que emitió el
    token: pedirlo con el de vidsrc.sh cuando lo firmó ythd.org daba 403.
    """
    params: Dict[str, Any] = {"type": content_type, "id": str(content_id)}
    if content_type == "tv":
        params["season"] = season
        params["episode"] = episode
    last_err: Optional[str] = None
    for endpoint in _VS_SRC_MIRRORS:
        try:
            ref = endpoint.rsplit("/", 1)[0] + "/"
            r = _SESSION.get(
                endpoint,
                params=params,
                headers={**_BROWSER, "Referer": ref, "Accept": "application/json"},
                timeout=_TIMEOUT,
            )
            if r.status_code >= 400:
                last_err = f"http_{r.status_code}"
                continue
            data = r.json()
            src = data.get("src") if isinstance(data, dict) else None
            if src and str(src).startswith("http"):
                print(f"[VIDSRC] vs_src OK via {endpoint.split('/')[2]} {str(src)[:80]}")
                return str(src), ref
            last_err = f"empty:{data}"
        except Exception as exc:
            last_err = str(exc)
            continue
    print(f"[VIDSRC] vs_src failed all mirrors last={last_err}")
    return None


def _extract_player_url(landing_html: str, landing_url: str) -> Optional[str]:
    m = re.search(r'"playerUrl"\s*:\s*"([^"]+)"', landing_html)
    if not m:
        return None
    pu = m.group(1).replace("\\u0026", "&").replace("\\/", "/")
    if pu.startswith("/"):
        base = f"{urlparse(landing_url).scheme}://{urlparse(landing_url).netloc}"
        pu = base + pu
    return pu


def _extract_config(player_html: str) -> Optional[Dict[str, Any]]:
    idx = player_html.find("CONFIG = {")
    if idx < 0:
        idx = player_html.find("CONFIG=")
    if idx < 0:
        return None
    i = player_html.find("{", idx)
    if i < 0:
        return None
    depth = 0
    for j in range(i, min(i + 12000, len(player_html))):
        ch = player_html[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                blob = player_html[i : j + 1].replace("\\u0026", "&")
                try:
                    return json.loads(blob)
                except Exception:
                    return None
    return None


def _decrypt_stream_urls(enc_b64: str, wasm_bytes: bytes) -> List[str]:
    """Descifra stream_urls con el WASM de VidSrc vía Node."""
    try:
        with tempfile.TemporaryDirectory() as td:
            enc_path = os.path.join(td, "enc.txt")
            wasm_path = os.path.join(td, "vs.wasm")
            js_path = os.path.join(td, "dec.js")
            with open(enc_path, "w", encoding="utf-8") as f:
                f.write(enc_b64.strip())
            with open(wasm_path, "wb") as f:
                f.write(wasm_bytes)
            js = f"""
const fs = require('fs');
const encB64 = fs.readFileSync({enc_path!r}, 'utf8').trim();
const wasmBytes = fs.readFileSync({wasm_path!r});
(async () => {{
  const mod = await WebAssembly.compile(wasmBytes);
  const inst = await WebAssembly.instantiate(mod, {{}});
  const ex = inst.exports;
  const enc = Buffer.from(encB64, 'base64');
  const ptr = ex.alloc(enc.length);
  new Uint8Array(ex.memory.buffer, ptr, enc.length).set(enc);
  const outLen = ex.decrypt(ptr, enc.length);
  const txt = new TextDecoder().decode(new Uint8Array(ex.memory.buffer, ptr + 12, outLen));
  process.stdout.write(txt);
}})().catch(e => {{ console.error(String(e)); process.exit(1); }});
"""
            with open(js_path, "w", encoding="utf-8") as f:
                f.write(js)
            out = subprocess.check_output(
                ["node", js_path],
                timeout=25,
                stderr=subprocess.STDOUT,
            )
            text = out.decode("utf-8", errors="replace")
            return [ln.strip() for ln in text.splitlines() if ln.strip().startswith("http")]
    except FileNotFoundError:
        print("[VIDSRC] node no disponible para descifrar WASM")
        return []
    except subprocess.CalledProcessError as exc:
        print(f"[VIDSRC] decrypt fail: {exc.output[:200] if exc.output else exc}")
        return []
    except Exception as exc:
        print(f"[VIDSRC] decrypt error: {exc}")
        return []


def _host_token(stream_url: str, referer: str, api_token: str = "") -> str:
    """GET {origin}/generate.php → JWT del CDN.

    El player manda el `api_token` del CONFIG como query: sin él el CDN
    responde 403 `invalid or mismatched api token` y el manifiesto queda en
    "no token" (401).
    """
    try:
        p = urlparse(stream_url)
        origin = f"{p.scheme}://{p.hostname}"
        token_url = origin + "/generate.php"
        if api_token:
            token_url += "?api_token=" + quote(api_token)
        r = _SESSION.get(
            token_url,
            headers={
                **_BROWSER,
                "Referer": referer or _PLAYER_HOST + "/",
                "Origin": _PLAYER_HOST,
                "Accept": "*/*",
            },
            timeout=_TIMEOUT,
        )
        if not r.ok:
            print(f"[VIDSRC] generate.php {r.status_code}")
            return ""
        t = (r.text or "").strip()
        if t.startswith("{"):
            try:
                j = r.json()
                t = str(j.get("token") or j.get("data") or j.get("result") or t)
            except Exception:
                pass
        return t
    except Exception as exc:
        print(f"[VIDSRC] generate.php error: {exc}")
        return ""


def _apply_token(url: str, token: str) -> str:
    if not token:
        return url
    if "__TOKEN__" in url:
        return url.replace("__TOKEN__", token)
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}token={quote(token)}"


def _probe_vidsrc_party(url: str) -> bool:
    r = None
    try:
        r = _SESSION.get(
            url,
            headers={**_BROWSER, "Referer": _VIDSRC_PARTY + "/", "Accept": "*/*"},
            timeout=(4, 8),
            stream=True,
        )
        if r.status_code >= 400:
            return False
        chunk = b""
        for part in r.iter_content(400):
            _cancel_check()
            chunk += part
            if len(chunk) >= 200:
                break
        text = chunk[:120].decode("utf-8", errors="ignore")
        return "#EXTM3U" in text or "video" in (r.headers.get("Content-Type") or "")
    except Exception:
        return False
    finally:
        if r is not None:
            r.close()


def _vidsrc_party(
    content_type: str, content_id: str, season: int = 1, episode: int = 1
) -> Optional[Dict[str, Any]]:
    """HLS directo desde vidsrc.party (sin Turnstile)."""
    cid = str(content_id or "").strip()
    for prefix in ("tmdb:", "imdb:"):
        if cid.lower().startswith(prefix):
            cid = cid[len(prefix):].strip()
            break
    if not cid:
        return None
    if content_type == "tv":
        path = f"tv/{quote(cid, safe='')}/{int(season)}/{int(episode)}"
    else:
        path = f"movie/{quote(cid, safe='')}"
    api_url = f"{_VIDSRC_PARTY_API}/{path}"
    key = (
        content_type,
        cid,
        int(season) if content_type == "tv" else 0,
        int(episode) if content_type == "tv" else 0,
    )
    cached = _party_cached(key)
    if cached is not _MISS:
        return cached
    # Candado por título: los cuatro providers de la familia que piden el
    # mismo título esperan al primero, pero títulos distintos no se bloquean.
    with _party_lock_for(key):
        cached = _party_cached(key)
        if cached is not _MISS:
            return cached
        out = _fetch_vidsrc_party(api_url)
        _party_store(key, out)
        return dict(out) if out else None


def _cache_get(cache: Dict[Any, Any], guard: threading.Lock, key: Any) -> Any:
    """Resultado en caché (dict o None si falló hace poco) o `_MISS`."""
    with guard:
        cached = cache.get(key)
        if cached and cached[0] > time.time():
            return dict(cached[1]) if cached[1] else None
    return _MISS


def _lock_for(locks: Dict[Any, threading.Lock], guard: threading.Lock, key: Any) -> threading.Lock:
    with guard:
        lock = locks.get(key)
        if lock is None:
            lock = locks[key] = threading.Lock()
        return lock


def _cache_store(
    cache: Dict[Any, Any],
    locks: Dict[Any, threading.Lock],
    guard: threading.Lock,
    key: Any,
    out: Optional[Dict[str, Any]],
    ttl: float,
    fail_ttl: float,
) -> None:
    now = time.time()
    with guard:
        # Un fallo también se guarda (menos tiempo) para que los demás
        # providers de la familia no repitan los intentos contra el origen.
        cache[key] = (now + (ttl if out else fail_ttl), out)
        # Limpia entradas vencidas y candados libres para que no crezcan sin límite.
        for k, (exp, _v) in list(cache.items()):
            if exp <= now:
                cache.pop(k, None)
        for k, lock in list(locks.items()):
            if k not in cache and k != key and not lock.locked():
                locks.pop(k, None)


def _party_cached(key: Tuple[str, str, int, int]) -> Any:
    return _cache_get(_PARTY_CACHE, _PARTY_LOCK, key)


def _party_lock_for(key: Tuple[str, str, int, int]) -> threading.Lock:
    return _lock_for(_PARTY_LOCKS, _PARTY_LOCK, key)


def _party_store(key: Tuple[str, str, int, int], out: Optional[Dict[str, Any]]) -> None:
    _cache_store(
        _PARTY_CACHE, _PARTY_LOCKS, _PARTY_LOCK, key, out, _PARTY_TTL, _PARTY_FAIL_TTL
    )


def _fetch_vidsrc_party(api_url: str) -> Optional[Dict[str, Any]]:
    # El token del stream dura poco y el origen responde 502/503/410 bajo
    # carga; hasta 3 intentos con pausa corta, sin tocar timeouts largos.
    for attempt in range(3):
        try:
            r = _SESSION.get(
                api_url,
                headers={
                    **_BROWSER,
                    "Referer": _VIDSRC_PARTY + "/",
                    "Origin": _VIDSRC_PARTY,
                    "Accept": "application/json",
                },
                timeout=(5, 12),
            )
            status = int(r.status_code or 0)
            if status >= 500 or status == 429:
                print(f"[VIDSRC] vidsrc.party API {status}")
                if attempt < 2:
                    time.sleep(0.6 * (attempt + 1))
                continue
            if status >= 400:
                print(f"[VIDSRC] vidsrc.party API {status}")
                break
            payload = r.json()
        except Exception as exc:
            print(f"[VIDSRC] vidsrc.party API error: {exc}")
            break
        file = payload.get("file") if isinstance(payload, dict) else None
        if not isinstance(file, dict):
            job = payload.get("job") if isinstance(payload, dict) else None
            if isinstance(job, dict) and job.get("status") == "running" and job.get("jobId"):
                # El origen sigue buscando fuente; no bloquear el lock.
                print("[VIDSRC] vidsrc.party job running")
            break
        stream = str(file.get("stream") or file.get("playlist") or "").strip()
        if not stream:
            break
        stream_url = urljoin(_VIDSRC_PARTY + "/", stream)
        if not _probe_vidsrc_party(stream_url):
            print(f"[VIDSRC] vidsrc.party probe FAIL {stream_url[:90]}")
            if attempt < 2:
                time.sleep(0.5)
            continue
        print(f"[VIDSRC] vidsrc.party OK {stream_url[:90]}")
        return {"stream_url": stream_url, "api_url": api_url}
    return None


def _vidsrc_work(
    content_type: str, content_id: str, season: int = 1, episode: int = 1
) -> Optional[Dict[str, Any]]:
    """MP4/HLS directo desde vidsrc.work/api/scrape (sin Turnstile)."""
    cid = str(content_id or "").strip()
    for prefix in ("tmdb:", "imdb:"):
        if cid.lower().startswith(prefix):
            cid = cid[len(prefix):].strip()
            break
    if not cid:
        return None
    key = (
        content_type,
        cid,
        int(season) if content_type == "tv" else 0,
        int(episode) if content_type == "tv" else 0,
    )
    cached = _cache_get(_WORK_CACHE, _WORK_LOCK, key)
    if cached is not _MISS:
        return cached
    with _lock_for(_WORK_LOCKS, _WORK_LOCK, key):
        cached = _cache_get(_WORK_CACHE, _WORK_LOCK, key)
        if cached is not _MISS:
            return cached
        out = _fetch_vidsrc_work(content_type, cid, season, episode)
        _cache_store(
            _WORK_CACHE, _WORK_LOCKS, _WORK_LOCK, key, out, _WORK_TTL, _WORK_FAIL_TTL
        )
        return dict(out) if out else None


def _probe_work(url: str) -> bool:
    """Comprueba una fuente de vidsrc.work sin el Origin de stellar.

    El proxy de youplex responde 403 si el Origin es stellarconductornexus y
    200/206 `video/mp4` con el de vidsrc.work (o sin Origin). Si el
    Content-Type ya es vídeo no hace falta leer el primer trozo (los MP4
    grandes tardan en arrancar).
    """
    r = None
    try:
        r = _SESSION.get(
            url,
            headers={
                **_BROWSER,
                "Referer": _VIDSRC_WORK + "/",
                "Origin": _VIDSRC_WORK,
                "Accept": "*/*",
            },
            timeout=(5, 12),
            stream=True,
        )
        if r.status_code >= 400:
            return False
        ctype = r.headers.get("Content-Type") or ""
        if "video" in ctype:
            return True
        chunk = b""
        for part in r.iter_content(400):
            _cancel_check()
            chunk += part
            if len(chunk) >= 200:
                break
        text = chunk[:120].decode("utf-8", errors="ignore")
        return "#EXTM3U" in text
    except Exception:
        return False
    finally:
        if r is not None:
            r.close()


def _fetch_vidsrc_work(
    content_type: str, cid: str, season: int, episode: int
) -> Optional[Dict[str, Any]]:
    params: Dict[str, str] = {
        "id": cid,
        "type": "tv" if content_type == "tv" else "movie",
    }
    if content_type == "tv":
        params["season"] = str(int(season))
        params["episode"] = str(int(episode))
    page = f"{_VIDSRC_WORK}/embed/{params['type']}/{quote(cid, safe='')}"
    if content_type == "tv":
        page += f"/{int(season)}/{int(episode)}"
    api_url = _VIDSRC_WORK_API + "?" + urlencode(params)
    try:
        r = _SESSION.get(
            _VIDSRC_WORK_API,
            params=params,
            headers={
                **_BROWSER,
                "Referer": page,
                "Origin": _VIDSRC_WORK,
                "Accept": "application/json",
            },
            timeout=(5, 45),
        )
        status = int(r.status_code or 0)
        if status >= 400:
            print(f"[VIDSRC] vidsrc.work API {status}")
            return None
        payload = r.json()
    except Exception as exc:
        print(f"[VIDSRC] vidsrc.work API error: {exc}")
        return None
    sources = payload.get("sources") if isinstance(payload, dict) else None
    if not isinstance(sources, list):
        return None
    candidates: List[Tuple[str, str]] = []
    for src in sources:
        if not isinstance(src, dict):
            continue
        # `url` viene por el proxy de youplex: el CDN directo (`rawUrl`) da 429
        # desde la VM, el proxy responde 206 video/mp4.
        stream = str(src.get("url") or src.get("rawUrl") or "").strip()
        if not stream.startswith("http"):
            continue
        stype = (
            "hls"
            if str(src.get("type") or "").lower() == "hls" or ".m3u8" in stream.lower()
            else "mp4"
        )
        candidates.append((stream, stype))
    for stream, stype in candidates[:4]:
        if _probe_work(stream):
            print(f"[VIDSRC] vidsrc.work OK {stream[:90]}")
            return {"stream_url": stream, "stream_type": stype, "api_url": api_url}
    print("[VIDSRC] vidsrc.work sin fuente viva")
    return None


def _use_vidsrc_work(
    result: Dict[str, Any],
    content_type: str,
    content_id: str,
    season: int,
    episode: int,
    reason: str,
) -> bool:
    fb = _vidsrc_work(content_type, content_id, season, episode)
    if not fb:
        return False
    url = str(fb["stream_url"])
    result["stream_url"] = url
    result["stream_type"] = fb.get("stream_type") or "mp4"
    result["candidates"] = _unique([url])
    result["providers"].extend([fb["api_url"], url])
    result["ref_url"] = _VIDSRC_WORK + "/"
    result["error"] = None
    result["via"] = "vidsrc.work"
    print(f"[VIDSRC] fallback vidsrc.work ({reason}) OK")
    try:
        from streams.hls_local import trust_host

        trust_host(url)
    except Exception:
        pass
    return True


def _use_vidsrc_party(
    result: Dict[str, Any],
    content_type: str,
    content_id: str,
    season: int,
    episode: int,
    reason: str,
) -> bool:
    fb = _vidsrc_party(content_type, content_id, season, episode)
    if not fb:
        return False
    url = str(fb["stream_url"])
    result["stream_url"] = url
    result["stream_type"] = "hls"
    result["candidates"] = _unique([url])
    result["providers"].extend([fb["api_url"], url])
    result["ref_url"] = _VIDSRC_PARTY + "/"
    result["error"] = None
    result["via"] = "vidsrc.party"
    print(f"[VIDSRC] fallback vidsrc.party ({reason}) OK")
    try:
        from streams.hls_local import trust_host

        trust_host(url)
    except Exception:
        pass
    return True


def _probe(url: str, referer: str, origin: Optional[str] = None) -> bool:
    r = None
    try:
        r = _SESSION.get(
            url,
            headers={
                **_BROWSER,
                "Referer": referer or _PLAYER_HOST + "/",
                "Origin": origin or _PLAYER_HOST,
                "Accept": "*/*",
            },
            timeout=(4, 6),
            stream=True,
        )
        chunk = b""
        for part in r.iter_content(400):
            _cancel_check()
            chunk += part
            if len(chunk) >= 200:
                break
        if r.status_code >= 400:
            return False
        text = chunk[:120].decode("utf-8", errors="ignore")
        return "#EXTM3U" in text or "video" in (r.headers.get("Content-Type") or "")
    except Exception:
        return False
    finally:
        if r is not None:
            r.close()


def _resolve_chain(content_type: str, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "stream_url": None,
        "stream_type": None,
        "candidates": [],
        "providers": [],
        "embed_url": None,
        "error": None,
        "source": "vidsrc",
    }

    # 2026-12: stellar gatea el player con Turnstile y data.vidsrc.sh exige un
    # apiToken que solo se obtiene resolviendo el captcha. vidsrc.party (misma
    # fuente que vidsrc.win) entrega el HLS directo desde la VM sin gate, así
    # que se intenta primero; stellar queda como respaldo si vidsrc.party falla.
    # Un solo intento por resolución: si falla aquí, los pasos de stellar de
    # abajo ya no vuelven a preguntarle (antes eran hasta 5 rondas de 3).
    if _use_vidsrc_party(
        result, content_type, content_id, season, episode, "primary"
    ):
        return result
    if _use_vidsrc_work(
        result, content_type, content_id, season, episode, "party_failed"
    ):
        return result

    signed = _vs_src(content_type, content_id, season, episode)
    if not signed:
        result["error"] = "vs_src_failed"
        return result
    landing, landing_ref = signed
    result["providers"].append(landing)

    try:
        r = _SESSION.get(
            landing,
            headers={**_BROWSER, "Referer": landing_ref, "Accept": "text/html"},
            timeout=_TIMEOUT,
        )
        r.raise_for_status()
        landing_html = r.text or ""
    except Exception as exc:
        result["error"] = f"landing_fetch: {exc}"
        return result

    player_url = _extract_player_url(landing_html, landing)
    if not player_url:
        result["error"] = "player_url_missing"
        return result
    result["providers"].append(player_url)
    result["ref_url"] = player_url  # el CDN valida este Referer/Origin (igual que el probe)
    print(f"[VIDSRC] player {player_url[:90]}")

    try:
        pr = _SESSION.get(
            player_url,
            headers={**_BROWSER, "Referer": landing, "Accept": "text/html"},
            timeout=_TIMEOUT,
        )
        pr.raise_for_status()
        player_html = pr.text or ""
    except Exception as exc:
        result["error"] = f"player_fetch: {exc}"
        return result

    cfg = _extract_config(player_html)
    if not cfg:
        result["error"] = "config_missing"
        return result

    # 2026-12: el player de stellar gatea las páginas con Turnstile invisible.
    # Sin resolver el captcha `apiToken` queda vacío y el API de stream_urls
    # responde 403 `invalid api token`; vidsrc.party entrega el HLS sin gate.
    if cfg.get("turnstile") and not str(cfg.get("apiToken") or "").strip():
        result["error"] = "vidsrc_turnstile_gate"
        return result

    # Películas: `api` ya trae todo. Series: el player no expone `api` sino
    # `streamBase` (…type=tv&tmdb=ID) y añade temporada/capítulo al pedirlo.
    api = str(cfg.get("api") or "")
    if not api and cfg.get("streamBase"):
        api = (
            str(cfg["streamBase"]).rstrip("&")
            + f"&season={int(season)}&episode={int(episode)}&stream_urls"
        )
    if not api:
        result["error"] = "config_missing"
        return result
    api_token = str(cfg.get("apiToken") or "")
    if api_token:
        api = api + ("&" if "?" in api else "?") + "api_token=" + quote(api_token)

    try:
        ar = _SESSION.get(
            api,
            headers={
                **_BROWSER,
                "Referer": player_url,
                "Origin": _PLAYER_HOST,
                "Accept": "application/json",
            },
            timeout=_TIMEOUT,
        )
        ar.raise_for_status()
        payload = ar.json()
    except Exception as exc:
        result["error"] = f"stream_api: {exc}"
        return result

    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        result["error"] = "stream_api_invalid"
        return result

    stream_field = data.get("stream_urls")
    raw_urls: List[str] = []

    if isinstance(stream_field, list):
        raw_urls = [str(u) for u in stream_field if str(u).startswith("http")]
    elif isinstance(stream_field, str) and stream_field.strip():
        vs = payload.get("vs") or {}
        wasm_url = vs.get("wasm_url") if isinstance(vs, dict) else None
        if not wasm_url:
            result["error"] = "wasm_url_missing"
            return result
        try:
            wr = _SESSION.get(wasm_url, timeout=_TIMEOUT)
            wr.raise_for_status()
            wasm_bytes = wr.content
        except Exception as exc:
            result["error"] = f"wasm_fetch: {exc}"
            return result
        raw_urls = _decrypt_stream_urls(stream_field, wasm_bytes)
        print(f"[VIDSRC] decrypted {len(raw_urls)} urls")
    else:
        result["error"] = "no_stream_urls"
        return result

    if not raw_urls:
        result["error"] = "decrypt_empty"
        return result

    # Token por host + probe (early exit al primer OK)
    working: List[str] = []
    token_cache: Dict[str, str] = {}
    for raw in raw_urls[:5]:
        origin = f"{urlparse(raw).scheme}://{urlparse(raw).hostname}"
        if origin not in token_cache:
            token_cache[origin] = _host_token(raw, player_url, api_token)
        stamped = _apply_token(raw, token_cache[origin])
        if _probe(stamped, player_url):
            working.append(stamped)
            print(f"[VIDSRC] probe OK {stamped[:90]}")
            break  # primer usable basta
        else:
            print(f"[VIDSRC] probe FAIL {stamped[:90]}")

    candidates = working or [
        _apply_token(u, token_cache.get(f"{urlparse(u).scheme}://{urlparse(u).hostname}", ""))
        for u in raw_urls
    ]
    result["candidates"] = _unique(candidates)[:2]
    # Este CDN cambia de dominio con cada título
    # (juniperandjade.space, pebblebeachpottery.space, …), así que no hay
    # allowlist fija que valga: el host que acabamos de validar se marca de
    # confianza temporal para que el proxy lo deje pasar. El chequeo
    # anti-SSRF (IP privada/DNS/puerto) se sigue aplicando en _host_ok.
    try:
        from streams.hls_local import trust_host

        for u in result["candidates"]:
            trust_host(u)
    except Exception:
        pass
    if working:
        result["stream_url"] = working[0]
        result["stream_type"] = "hls"
    elif candidates:
        result["stream_url"] = candidates[0]
        result["stream_type"] = "hls"
        result["error"] = "unprobed_fallback"
    else:
        result["error"] = "no_stream_found"
    return result


def resolve_movie(content_id: str) -> Dict[str, Any]:
    print(f"[VIDSRC] resolve movie {content_id}")
    t0 = time.time()
    data = _resolve_chain("movie", content_id)
    data["embed_url"] = EMBED_MOVIE.format(content_id=content_id)
    data["source"] = "vidsrc"
    print(
        f"[VIDSRC] done movie in {time.time()-t0:.1f}s "
        f"url={(data.get('stream_url') or '')[:80]} err={data.get('error')}"
    )
    return data


def resolve_tv(content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    print(f"[VIDSRC] resolve tv {content_id} S{season}E{episode}")
    t0 = time.time()
    data = _resolve_chain("tv", content_id, season, episode)
    data["embed_url"] = EMBED_TV.format(
        content_id=content_id, season=season, episode=episode
    )
    data["source"] = "vidsrc"
    print(
        f"[VIDSRC] done tv in {time.time()-t0:.1f}s "
        f"url={(data.get('stream_url') or '')[:80]} err={data.get('error')}"
    )
    return data
