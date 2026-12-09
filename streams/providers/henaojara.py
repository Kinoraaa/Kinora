"""HenaoJara (ww1.henaojara.net): anime subtitulado y doblado al latino.

1) /animes?buscar=<título> → fichas ./anime/<slug>. Cada temporada y cada audio
   es una ficha aparte: <slug>, <slug>-2nd-season, <slug>-latino…
2) /anime/<slug> → `var eps = [[número, _, sufijo], …]`; el episodio vive en
   /ver/<slug>-<número>[-<sufijo>].
3) La página del episodio trae data-encrypt (hex). POST /hj acc=opt devuelve
   los servidores, cada URL en hexadecimal (filemoon, dood, lulu, vidhide,
   streamwish, voe, mixdrop).
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import get, post
from streams.providers.season_slugs import pick_slug
from streams.title_match import search_queries
from streams.validate import validate_stream

_BASE = "https://ww1.henaojara.net"
_HEADERS = {"Accept-Language": "es-ES,es;q=0.9", "Referer": _BASE + "/"}
_TIMEOUT = 15
# Orden de prueba: los que dan m3u8/mp4 directo primero.
_HOSTER_RANK = ("streamwish", "mixdrop", "voe", "filelions", "vidhide", "lulu", "dood", "byse", "filemoon")


def lang_of(slug: str):
    """('es-MX'|'sub', slug sin sufijo) para una ficha de HenaoJara."""
    if slug.endswith("-latino"):
        return "es-MX", slug[: -len("-latino")]
    if slug.endswith(("-castellano", "-espanol")):
        return None
    return "sub", slug


def episode_path(slug: str, eps, episode: int) -> Optional[str]:
    """Ruta /ver/… del episodio según `var eps` de la ficha."""
    for entry in eps or []:
        if not entry or str(entry[0]) != str(int(episode)):
            continue
        suffix = str(entry[2]) if len(entry) > 2 and entry[2] else ""
        return f"/ver/{slug}-{int(episode)}" + (f"-{suffix}" if suffix else "")
    return None


def decode_options(html: str) -> List[str]:
    """URLs de los servidores de la respuesta de /hj (atributo encrypt en hex)."""
    out = []
    for raw in re.findall(r'encrypt="([0-9a-fA-F]+)"', html or ""):
        try:
            url = bytes.fromhex(raw).decode("utf-8", "ignore").strip()
        except ValueError:
            continue
        if url.startswith("https://") and url not in out:
            out.append(url)
    return out


def _rank(url: str) -> int:
    low = url.lower()
    for index, name in enumerate(_HOSTER_RANK):
        if name in low:
            return index
    return len(_HOSTER_RANK)


def _get(url: str) -> str:
    cancel.check()
    try:
        response = get(url, headers=_HEADERS, timeout=_TIMEOUT)
    except Exception:  # noqa: BLE001 - red caída o URL rota: sin resultado
        cancel.check()
        return ""
    return response.text if response.status_code == 200 else ""


def _search(query: str) -> List[str]:
    html = _get(f"{_BASE}/animes?buscar={quote(query)}")
    return list(dict.fromkeys(re.findall(r'href="\./anime/([a-z0-9-]+)"', html)))


class HenaoJaraProvider(BaseProvider):
    name = "henaojara"
    langs = ("es", "es-MX", "sub")

    def resolve_movie(self, content_id, **kwargs: Any) -> Dict[str, Any]:
        return empty_result(self.name, error="henaojara_tv_only")

    def resolve_tv(self, content_id, season: int = 1, episode: int = 1, **kwargs: Any) -> Dict[str, Any]:
        lang = "sub" if cancel.audio_language.get() == "sub" else "es-MX"
        titles = self.titles(content_id, is_tv=True)
        if not titles:
            return empty_result(self.name, error="henaojara_needs_title")
        year = getattr(titles, "year", None)

        slug = None
        for query in search_queries(titles, limit=3):
            slugs = _search(query)
            slug = pick_slug(titles, slugs, season=season, lang_of=lang_of, lang=lang, year=year)
            if slug:
                break
        if not slug:
            return empty_result(self.name, error="not_in_catalog")

        page = f"{_BASE}/anime/{slug}"
        match = re.search(r"var eps = (\[.*?\]);", _get(page))
        try:
            eps = json.loads(match.group(1)) if match else []
        except ValueError:
            eps = []
        path = episode_path(slug, eps, episode)
        if not path:
            return empty_result(self.name, error="episode_not_found", ref_url=page)

        ep_url = _BASE + path
        code = re.search(r'data-encrypt="([0-9a-fA-F]+)"', _get(ep_url))
        if not code:
            return empty_result(self.name, error="henaojara_no_options", ref_url=ep_url)
        cancel.check()
        response = post(
            f"{_BASE}/hj",
            data={"acc": "opt", "i": code.group(1)},
            headers=dict(_HEADERS, **{"Referer": ep_url, "X-Requested-With": "XMLHttpRequest", "Origin": _BASE}),
            timeout=_TIMEOUT,
        )
        embeds = sorted(decode_options(response.text if response.status_code == 200 else ""), key=_rank)
        if not embeds:
            return empty_result(self.name, error="no_embeds", ref_url=ep_url)
        print(f"[HENAOJARA] {slug} ep={episode} lang={lang} embeds={len(embeds)}", flush=True)
        return _playable(self.name, embeds, ep_url)


def _playable(name: str, embeds: List[str], ref_url: str) -> Dict[str, Any]:
    """Primer hoster cuyo vídeo pasa la validación.

    Se prueba hoster a hoster (no solo el primero que responde) y cada vídeo se
    valida con el Referer de su propio hoster: los CDN de lulu/streamwish lo
    exigen y, sin él, un enlace bueno se daba por caído.
    """
    from streams.providers.hosters import resolve_hoster_url

    tried = []
    for embed in embeds[:8]:
        cancel.check()
        parts = urlsplit(embed)
        referer = f"{parts.scheme}://{parts.hostname}/"
        tried.append(parts.hostname or "?")
        try:
            urls = resolve_hoster_url(embed, referer=ref_url)
        except Exception:  # noqa: BLE001 - un hoster roto no corta la búsqueda
            cancel.check()
            continue
        for url in dict.fromkeys(urls or []):
            path = url.lower().split("?")[0]
            if not url.startswith("http") or path.endswith((".css", ".js", ".json", ".png", ".jpg", ".svg", ".html")):
                continue
            kind = "mp4" if path.endswith(".mp4") or "mp4upload" in url or "mxcontent" in url else "hls"
            ok, _ = validate_stream(url, stream_type=kind, ref=referer)
            if ok:
                print(f"[{name.upper()}] OK {parts.hostname} {url[:70]}", flush=True)
                return ok_result(name, stream_url=url, stream_type=kind, ref_url=ref_url,
                                 candidates=[url], headers={"Referer": referer})
    print(f"[{name.upper()}] sin vídeo válido en {','.join(tried)}", flush=True)
    return with_iframes(empty_result(name, error="hoster_empty", ref_url=ref_url), embeds, ref_url)


def with_iframes(result: Dict[str, Any], embeds: List[str], ref_url: str) -> Dict[str, Any]:
    """Añade los reproductores embebibles como último recurso (ver streams.iframes)."""
    from streams.iframes import iframe_fallbacks

    iframes = iframe_fallbacks(embeds, referer=ref_url)
    if iframes:
        print(f"[{str(result.get('provider') or '').upper()}] iframe de respaldo: {len(iframes)}", flush=True)
        result["iframes"] = iframes
    return result
