"""DoramasYT (www.doramasyt.com): doramas doblados al latino y subtitulados.

1) /buscar?q=<título> → fichas /dorama/<slug>-latino-sub-espanol (audio
   latino) y /dorama/<slug>-sub-espanol (audio original con subtítulos).
2) La ficha enlaza /ver/<slug-episodio>-episodio-<n>.
3) Cada servidor del episodio es un botón data-player (cifrado por el sitio);
   su reproductor /reproductor?video=<data-player>&player=<nombre> responde con
   el iframe del hoster (voe, lulu, mixdrop, dood, mp4upload, filemoon…).
"""
from __future__ import annotations

import html as html_lib
import re
import unicodedata
from typing import Any, Dict, List
from urllib.parse import quote

from streams import cancel
from streams.base import BaseProvider, empty_result
from streams.http_client import get
from streams.providers.henaojara import _playable
from streams.providers.season_slugs import pick_slug
from streams.title_match import search_queries

_BASE = "https://www.doramasyt.com"
_HEADERS = {"Accept-Language": "es-ES,es;q=0.9", "Referer": _BASE + "/"}
_TIMEOUT = 15
# Servidores que no dan un vídeo reproducible (mega cifra en el cliente;
# gofile es un hosting de archivos, no un reproductor).
_SKIP = ("mega", "gofile")
_RANK = (
    "mxdrop", "mixdrop", "mp4upload", "savefiles", "hexload", "voe", "lulu",
    "filemoon", "doodstream", "dood", "streamtape",
)


def lang_of(slug: str):
    """('es-MX'|'sub', slug sin sufijo) para una ficha de DoramasYT."""
    if slug.endswith("-latino-sub-espanol"):
        return "es-MX", slug[: -len("-latino-sub-espanol")]
    if slug.endswith("-sub-espanol"):
        return "sub", slug[: -len("-sub-espanol")]
    return None


def slugify(text: str) -> str:
    folded = unicodedata.normalize("NFKD", (text or "").lower())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch)).replace("'", "").replace("’", "")
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")


def direct_slugs(titles, season: int, lang: str) -> List[str]:
    """Slugs probables de la ficha a partir de los títulos de TMDB."""
    suffix = "-latino-sub-espanol" if lang == "es-MX" else "-sub-espanol"
    out = []
    for title in list(titles)[:4]:
        base = slugify(title)
        if not base:
            continue
        if int(season or 1) == 1:
            bases = [base]
        else:
            bases = [f"{base}-{season}", f"{base}-season-{season}", f"{base}-temporada-{season}"]
        out.extend(b + suffix for b in bases)
    return list(dict.fromkeys(out))


def same_year(page_html: str, year) -> bool:
    """La ficha es la misma serie (±1 año): descarta remakes con el mismo nombre."""
    match = re.search(r'"startDate":\s*"(\d{4})', page_html or "")
    return not (year and match) or abs(int(match.group(1)) - int(year)) <= 1


def episode_url(page_html: str, episode: int):
    """URL del episodio pedido a partir de los enlaces /ver/ de la ficha."""
    links = re.findall(r'href="(https://www\.doramasyt\.com/ver/([a-z0-9-]+)-episodio-(\d+))"', page_html or "")
    for full, _, number in links:
        if int(number) == int(episode):
            return full
    if links:
        # La ficha solo enlaza el primero: el resto sigue el mismo patrón.
        return f"{_BASE}/ver/{links[0][1]}-episodio-{int(episode)}"
    return None


def servers(page_html: str) -> List[tuple]:
    """[(nombre, data-player, usa_api)] del episodio, en orden de preferencia."""
    found = re.findall(
        r'data-player="([^"]+)"\s*data-usa-api="(\d)"[^>]*>\s*([^<]+?)\s*<', page_html or ""
    )
    out = [(name.strip().lower(), player, api) for player, api, name in found]
    out = [entry for entry in out if not any(skip in entry[0] for skip in _SKIP)]

    def rank(entry):
        for index, key in enumerate(_RANK):
            if key in entry[0]:
                return index
        return len(_RANK)

    return sorted(out, key=rank)


def _get(url: str, referer: str = "") -> str:
    cancel.check()
    headers = dict(_HEADERS, **({"Referer": referer} if referer else {}))
    try:
        response = get(url, headers=headers, timeout=_TIMEOUT)
    except Exception:  # noqa: BLE001 - red caída o URL rota: sin resultado
        cancel.check()
        return ""
    return response.text if response.status_code == 200 else ""


class DoramasYtProvider(BaseProvider):
    name = "doramasyt"
    langs = ("es", "es-MX", "sub")

    def resolve_movie(self, content_id, **kwargs: Any) -> Dict[str, Any]:
        return empty_result(self.name, error="doramasyt_tv_only")

    def resolve_tv(self, content_id, season: int = 1, episode: int = 1, **kwargs: Any) -> Dict[str, Any]:
        lang = "sub" if cancel.audio_language.get() == "sub" else "es-MX"
        titles = self.titles(content_id, is_tv=True)
        if not titles:
            return empty_result(self.name, error="doramasyt_needs_title")
        year = getattr(titles, "year", None)

        slug, page_html = None, ""
        for query in search_queries(titles, limit=3):
            found = re.findall(r'href="https://www\.doramasyt\.com/dorama/([a-z0-9-]+)"',
                               _get(f"{_BASE}/buscar?q={quote(query)}"))
            slug = pick_slug(titles, found, season=season, lang_of=lang_of, lang=lang, year=year)
            if slug:
                page_html = _get(f"{_BASE}/dorama/{slug}")
                break
        if not slug:
            # El buscador pide verificación de Cloudflare a las IP de servidor;
            # las fichas no: se prueba el slug que sale de cada título de TMDB.
            for candidate in direct_slugs(titles, season, lang):
                page_html = _get(f"{_BASE}/dorama/{candidate}")
                if page_html:
                    slug = candidate
                    break
        if not slug:
            return empty_result(self.name, error="not_in_catalog")

        page = f"{_BASE}/dorama/{slug}"
        if int(season or 1) == 1 and not same_year(page_html, year):
            return empty_result(self.name, error="year_mismatch", ref_url=page)
        ep_url = episode_url(page_html, episode)
        if not ep_url:
            return empty_result(self.name, error="episode_not_found", ref_url=page)
        ep_html = _get(ep_url, page)
        key = re.search(r'data-key="([^"]+)"', ep_html)
        if not key:
            return empty_result(self.name, error="episode_not_found", ref_url=ep_url)
        player = html_lib.unescape(key.group(1))

        embeds = []
        for name, data, api in servers(ep_html)[:6]:
            url = f"{player}{data}&player={quote(name)}" if api == "1" else data
            frame = re.search(r'(https://[^"\'\s<>]+/(?:e|v|embed|f)/[^"\'\s<>]+|https://[^"\'\s<>]+/embed-[^"\'\s<>]+)',
                              _get(url, ep_url))
            if frame:
                embeds.append(frame.group(1))
        if not embeds:
            return empty_result(self.name, error="no_embeds", ref_url=ep_url)
        print(f"[DORAMASYT] {slug} ep={episode} lang={lang} embeds={len(embeds)}", flush=True)
        return _playable(self.name, embeds, ep_url)
