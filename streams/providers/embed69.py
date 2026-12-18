"""
Provider ES: embed69.org (SoloLatino ecosystem).

1) GET https://embed69.org/f/{imdb}  (tv: {imdb}-{s:02d}x{ep:02d})
   Referer: https://sololatino.net/
2) Si el borde responde con Anubis (PoW), resolverlo: nonce tal que
   SHA256(randomData+nonce) empiece por `difficulty` ceros hex, y luego
   GET /.within.website/x/cmd/anubis/api/pass-challenge
3) key = SHA256(LINK_CHALLENGE + LINK_SALT)  (esquema dataLink actual)
   · legado: key = SHA256(challenge+nonce+salt)
4) AES-256-CBC de cada link (IV 16 bytes + ciphertext)
5) Resolver hosters (streamwish/vidhide → m3u8)

Requiere openssl en PATH (imagen Docker ya lo suele tener).
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams import cancel as _cancel
from streams.providers.hosters import resolve_hoster_url
from streams.concurrent_lookup import discovery

_BASE = "https://embed69.org"
_REF = "https://sololatino.net/"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 8
_MAX_NONCE = 5_000_000

_PACKER_RE = re.compile(
    r"eval\(function\(p,a,c,k,e,(?:d|r)\).*?\}\('((?:\\'|[^'])*)',(\d+),(\d+),'((?:\\'|[^'])*)'\.split\('\|'\)",
    re.DOTALL,
)

# Prefer hosters that usually yield HLS via packer
_HOSTER_PRIORITY = ("vidhide", "streamwish", "voe", "filemoon", "doodstream")


def _imdb(content_id: str) -> Optional[str]:
    cid = (content_id or "").strip()
    if cid.startswith("tt") and cid[2:].isdigit():
        return cid
    return None


def _solve_pow(challenge: str, difficulty: int, salt: str) -> Optional[bytes]:
    """PoW con hashlib.copy(): reutiliza el estado tras 'challenge' en vez de
    re-hashear la cadena completa en cada intento (5M de SHA256 en Python puro
    era el cuello de botella del provider)."""
    prefix = "0" * int(difficulty)
    base = hashlib.sha256(challenge.encode())
    for nonce in range(_MAX_NONCE):
        h = base.copy()
        h.update(str(nonce).encode())
        if h.hexdigest().startswith(prefix):
            key = base.copy()
            key.update(f"{nonce}{salt}".encode())
            return key.digest()
    return None


def _aes_cbc_decrypt(ct: bytes, key: bytes, iv: bytes) -> Optional[bytes]:
    """AES-256-CBC con cryptography; openssl solo como último recurso."""
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        dec = Cipher(algorithms.AES(key[:32]), modes.CBC(iv)).decryptor()
        return dec.update(ct) + dec.finalize()
    except ImportError:
        pass
    except Exception:
        return None
    try:
        p = subprocess.run(
            [
                "openssl",
                "enc",
                "-aes-256-cbc",
                "-d",
                "-K",
                key[:32].hex(),
                "-iv",
                iv.hex(),
            ],
            input=ct,
            capture_output=True,
            timeout=5,
        )
        if p.returncode != 0 or not p.stdout:
            return None
        return p.stdout
    except Exception:
        return None


def _decrypt_aes(b64: str, key: bytes) -> Optional[str]:
    try:
        raw = base64.b64decode(b64)
        if len(raw) < 17:
            return None
        iv, ct = raw[:16], raw[16:]
        pt = _aes_cbc_decrypt(ct, key, iv)
        if not pt:
            return None
        pad = pt[-1]
        if 1 <= pad <= 16 and all(b == pad for b in pt[-pad:]):
            pt = pt[:-pad]
        text = pt.decode("utf-8", errors="replace").strip()
        return text if text.startswith("http") else None
    except Exception:
        return None


def _base_n(n: int, base: int) -> str:
    chars = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if n == 0:
        return "0"
    s = ""
    while n:
        s = chars[n % base] + s
        n //= base
    return s


def _unpack_packer(html: str) -> str:
    parts: List[str] = []
    for m in _PACKER_RE.finditer(html or ""):
        try:
            payload, a, c, kstr = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
            keys = kstr.split("|")
            p = payload
            while c:
                c -= 1
                if c < len(keys) and keys[c]:
                    # lambda: un backslash en la clave se interpretaría como
                    # plantilla de reemplazo y rompería el unpack.
                    p = re.sub(
                        r"\b" + re.escape(_base_n(c, a)) + r"\b",
                        lambda _m, _k=keys[c]: _k,
                        p,
                    )
            parts.append(p)
        except Exception:
            continue
    return "\n".join(parts)


def _m3u8_from_text(text: str, base: str = "") -> List[str]:
    found: List[str] = []
    seen = set()
    for u in re.findall(r'https?://[^\s"\'<>\\]+', text or ""):
        u = u.replace("\\/", "/").rstrip("\\")
        if ".m3u8" in u.lower() and u not in seen:
            seen.add(u)
            found.append(u)
    for m in re.finditer(
        r'["\'](/stream/[^"\']+\.m3u8[^"\']*)["\']', text or "", re.I
    ):
        path = m.group(1).replace("\\/", "/")
        if base:
            from urllib.parse import urljoin

            abs_u = urljoin(base, path)
            if abs_u not in seen:
                seen.add(abs_u)
                found.append(abs_u)
    return found


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": _UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "es-419,es;q=0.9,en;q=0.8",
            "Referer": _REF,
        }
    )
    return s


# (origen, prefijo, sufijo, referer). pelismart.mov sirve la misma página
# (dataLink + LINK_CHALLENGE/LINK_SALT) en /vidurl/; embed69.org bloquea por
# ASN a los datacenter (Cloudflare 1005), así que el espejo cubre ese caso.
_MIRRORS = (
    (_BASE, "/f/", "", _REF),
    ("https://pelismart.mov", "/vidurl/", "/", "https://pelismart.mov/"),
    ("https://pelispedia.mov", "/vidurl/", "/", "https://pelispedia.mov/"),
)

# Los espejos van primero: embed69.org bloquea por ASN a la VM (Cloudflare 1005)
# y también a WARP; los espejos responden 200 desde la VM, así la página y los
# hosters se resuelven con la IP de la VM (sin proxy ni navegador).
_MIRROR_ORDER = (_MIRRORS[1], _MIRRORS[2], _MIRRORS[0])


def _page_path(
    imdb: str, season: Optional[int], episode: Optional[int], mirror: Tuple[str, str, str, str] = _MIRRORS[0]
) -> str:
    # El sitio renombró el formato: `-1x01` (temporada sin cero) responde 200;
    # con cero delante (`-01x01`) devuelve 404.
    base, prefix, suffix, _ = mirror
    if season is not None and episode is not None:
        return f"{base}{prefix}{imdb}-{int(season)}x{int(episode):02d}{suffix}"
    return f"{base}{prefix}{imdb}{suffix}"


# --- Anubis (PoW de borde: /.within.website/x/cmd/anubis) -------------------
_ANUBIS_RE = re.compile(
    r'<script id="anubis_challenge" type="application/json">(.*?)</script>', re.S
)
_ANUBIS_PASS = "/.within.website/x/cmd/anubis/api/pass-challenge"


def _solve_anubis(payload: str) -> Optional[Dict[str, str]]:
    """PoW 'fast' de Anubis: SHA256(randomData + nonce) con N ceros hex iniciales."""
    try:
        data = json.loads(payload)
        rules = data.get("rules") or {}
        ch = data.get("challenge") or {}
        random_data = str(ch.get("randomData") or "")
        cid = str(ch.get("id") or "")
        difficulty = int(rules.get("difficulty") or 0)
    except Exception:
        return None
    if not random_data or difficulty <= 0:
        return None
    prefix = "0" * difficulty
    base = hashlib.sha256(random_data.encode())
    for nonce in range(_MAX_NONCE):
        h = base.copy()
        h.update(str(nonce).encode())
        digest = h.hexdigest()
        if digest.startswith(prefix):
            return {"id": cid, "response": digest, "nonce": str(nonce)}
    return None


def _anubis_pass(sess: requests.Session, path: str, html: str, base: str = _BASE) -> str:
    """Resuelve el reto de Anubis y devuelve el HTML real de la ficha.

    Anubis puede emitir un reto nuevo si la cookie de sesión aún no está
    asentada; se intenta más de una vez (el PoW cuesta ~0,1 s).
    """
    for attempt in range(3):
        m = _ANUBIS_RE.search(html or "")
        if not m:
            return html
        sol = _solve_anubis(m.group(1))
        if not sol:
            print("[EMBED69] anubis pow fail", flush=True)
            return html
        started = time.monotonic()
        try:
            sess.get(
                base + _ANUBIS_PASS,
                params={
                    **sol,
                    "redir": path[len(base) :] or "/",
                    "elapsedTime": "1500",
                },
                timeout=_TIMEOUT,
            )
            r = sess.get(path, timeout=_TIMEOUT)
            if r.status_code == 200 and not _ANUBIS_RE.search(r.text or ""):
                print(
                    f"[EMBED69] anubis ok en {time.monotonic() - started:.2f}s"
                    f" intento={attempt + 1}",
                    flush=True,
                )
                return r.text or ""
            html = r.text or html
        except Exception as exc:  # noqa: BLE001
            print(f"[EMBED69] anubis error: {exc}", flush=True)
            return html
    return html


_DATA_LINK_RE = re.compile(
    r"dataLink\s*=\s*(\[.*?\]);\s*(?:let|const|var)\s+\w", re.S
)


# Grupo de dataLink que corresponde a cada audio pedido. SUB es el audio
# original con subtítulos: nunca se sirve como español.
# SUB = audio original con subtítulos en español: solo para la cadena «sub».
_GROUP_LANGS = {"es-MX": ("LAT",), "es": ("LAT",), "es-ES": ("ESP",), "sub": ("SUB",)}


def _group_lang(group: Dict[str, Any]) -> str:
    label = str((group or {}).get("video_language") or "").upper()
    if "LAT" in label:
        return "LAT"
    if "SUB" in label or "VOSE" in label:
        return "SUB"
    if "ESP" in label or "CAST" in label:
        return "ESP"
    return label


def _decrypt_data_links(html: str) -> List[Tuple[str, str]]:
    """Esquema actual: dataLink JSON + clave AES = SHA256(LINK_CHALLENGE|LINK_SALT).

    Los grupos vienen por idioma (LAT / ESP / SUB) con los mismos hosters. Solo
    se usan los del audio pedido: mezclar grupos hacía que, al fallar un
    candidato latino, el reproductor saltara al castellano o al SUB (audio
    original en inglés) en mitad de la película.
    """
    m_c = re.search(r"LINK_CHALLENGE\s*=\s*['\"]([^'\"]+)", html or "")
    m_s = re.search(r"LINK_SALT\s*=\s*['\"]([^'\"]+)", html or "")
    m_d = _DATA_LINK_RE.search(html or "")
    if not (m_c and m_s and m_d):
        return []
    key = hashlib.sha256((m_c.group(1) + m_s.group(1)).encode()).digest()
    try:
        groups = json.loads(m_d.group(1))
    except Exception:
        print("[EMBED69] dataLink ilegible", flush=True)
        return []

    wanted = _GROUP_LANGS.get(_cancel.audio_language.get() or "es-MX", ())
    out: List[Tuple[str, str]] = []
    for group in groups:
        if _group_lang(group) not in wanted:
            continue
        for entry in (group or {}).get("sortedEmbeds") or []:
            name = str((entry or {}).get("servername") or "").lower()
            link = str((entry or {}).get("link") or "")
            if not link:
                continue
            dec = _decrypt_aes(link.replace("\\/", "/"), key)
            if dec:
                out.append((name, dec))
    return out


def _decrypt_embeds(html: str) -> List[Tuple[str, str]]:
    if _DATA_LINK_RE.search(html or ""):
        # Con dataLink no se cae al esquema viejo: sin grupo del idioma, no hay enlaces.
        return _decrypt_data_links(html)
    return _decrypt_embeds_pow(html)


def _decrypt_embeds_pow(html: str) -> List[Tuple[str, str]]:
    m_c = re.search(r"POW_CHALLENGE\s*=\s*['\"]([^'\"]+)", html)
    m_d = re.search(r"POW_DIFFICULTY\s*=\s*(\d+)", html)
    m_s = re.search(r"POW_SALT\s*=\s*['\"]([^'\"]+)", html)
    if not (m_c and m_d and m_s):
        return []
    key = _solve_pow(m_c.group(1), int(m_d.group(1)), m_s.group(1))
    if not key:
        print("[EMBED69] pow fail")
        return []
    out: List[Tuple[str, str]] = []
    for name, link in re.findall(
        r'\{"servername":"([^"]+)","link":"([^"]+)","type":"video"\}', html
    ):
        dec = _decrypt_aes(link.replace("\\/", "/"), key)
        if dec:
            out.append((name.lower(), dec))
    return out


def _resolve_hoster(sess: requests.Session, name: str, url: str, base: str = _BASE) -> List[str]:
    # StreamWish / VidHide / VOE / Filemoon vía módulo hosters (mirrors + packer + LUT)
    try:
        streams = resolve_hoster_url(url, referer=base + "/")
        if streams:
            return streams
    except Exception as exc:
        print(f"[EMBED69] hosters module {name}: {exc}")
    # Fallback local (packer simple)
    try:
        r = sess.get(
            url,
            headers={
                "Referer": base + "/",
                "Origin": base,
                "Sec-Fetch-Dest": "iframe",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "cross-site",
            },
            timeout=_TIMEOUT,
        )
    except Exception as exc:
        print(f"[EMBED69] hoster {name} fail: {exc}")
        return []
    html = r.text or ""
    streams = _m3u8_from_text(html, url)
    if streams:
        return streams
    unpacked = _unpack_packer(html)
    if unpacked:
        streams = _m3u8_from_text(unpacked, url)
    return list(dict.fromkeys(streams))


def _load_embeds(
    sess: requests.Session, imdb: str, season: Optional[int], episode: Optional[int], mirror
) -> Tuple[List[Tuple[str, str]], str, str]:
    """Devuelve (embeds, error, url de la página) para un espejo."""
    base, _, _, referer = mirror
    path = _page_path(imdb, season, episode, mirror)
    try:
        r = sess.get(path, headers={"Referer": referer}, timeout=_TIMEOUT)
    except Exception as exc:
        _cancel.check()
        print(f"[EMBED69] page fail {base}: {exc}")
        return [], "embed69_page_error", path
    if r.status_code == 404:
        return [], "embed69_not_found", path
    if r.status_code >= 400:
        print(f"[EMBED69] page {r.status_code} {base}")
        return [], "embed69_page_error", path

    html = r.text or ""
    if _ANUBIS_RE.search(html):
        html = _anubis_pass(sess, path, html, base)
    if re.search(r"<title>\s*404", html):
        return [], "embed69_not_found", path

    embeds = _decrypt_embeds(html)
    if not embeds:
        # Anubis sin resolver o página con otro blindaje: no es un fallo del hoster.
        return [], "embed69_challenge" if _ANUBIS_RE.search(html) else "embed69_no_links", path
    return embeds, "", path


def _resolve(imdb: str, season: Optional[int] = None, episode: Optional[int] = None) -> Dict[str, Any]:
    label = f"{imdb}" + (f" S{season}E{episode}" if season else "")
    print(f"[EMBED69] resolve {label}")
    sess = _session()
    embeds: List[Tuple[str, str]] = []
    errors: List[str] = []
    path, base = "", _BASE
    for mirror in _MIRROR_ORDER:
        embeds, err, path = _load_embeds(sess, imdb, season, episode, mirror)
        if embeds:
            base = mirror[0]
            break
        errors.append(err)
    if not embeds:
        # Un espejo bloqueado no tapa el 404 del otro; un reto o página sin links sí cuenta.
        specific = [e for e in errors if e not in ("embed69_not_found", "embed69_page_error")]
        err = specific[0] if specific else (
            "embed69_not_found" if "embed69_not_found" in errors else "embed69_page_error"
        )
        return empty_result("embed69", error=err, ref_url=path)

    # Ordenar por prioridad de hoster
    def prio(item: Tuple[str, str]) -> int:
        name = item[0]
        try:
            return _HOSTER_PRIORITY.index(name)
        except ValueError:
            return 99

    embeds = sorted(embeds, key=prio)  # estable: dentro del mismo idioma
    print(f"[EMBED69] {len(embeds)} embeds decrypted")

    cookies = sess.cookies.copy()

    def try_embed(embed):
        name, url = embed
        with _session() as worker_session:
            worker_session.cookies.update(cookies)
            streams = _resolve_hoster(worker_session, name, url, base)
        if streams:
            print(f"[EMBED69] hoster {name} → {len(streams)} streams")
        return streams

    all_streams = discovery.first(try_embed, embeds[:8])
    if not all_streams:
        return empty_result("embed69", error="embed69_no_m3u8", ref_url=path)

    all_streams = list(dict.fromkeys(all_streams))
    return ok_result(
        "embed69",
        all_streams[0],
        stream_type="hls",
        candidates=all_streams,
        ref_url=_REF,
    )


_EMBED_URL_RE = re.compile(r"embed69\.org/f/(tt\d+)(?:-(\d+)x(\d+))?", re.I)


def resolve_embed_url(url: str) -> Optional[Dict[str, Any]]:
    """Resuelve una URL /f/tt... de embed69 (la usan providers que lo incrustan)."""
    m = _EMBED_URL_RE.search(url or "")
    if not m:
        return None
    season = int(m.group(2)) if m.group(2) else None
    episode = int(m.group(3)) if m.group(3) else None
    result = _resolve(m.group(1), season, episode)
    return result if result.get("stream_url") else None


class Embed69Provider(BaseProvider):
    name = "embed69"
    langs = ("es", "es-MX", "es-ES", "sub")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        imdb = _imdb(content_id)
        if not imdb:
            return empty_result(self.name, error="embed69_needs_imdb", ref_url=_REF)
        return _resolve(imdb)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        imdb = _imdb(content_id)
        if not imdb:
            return empty_result(self.name, error="embed69_needs_imdb", ref_url=_REF)
        return _resolve(imdb, season, episode)
