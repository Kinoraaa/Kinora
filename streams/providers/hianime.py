"""
Provider EN-anime: HiAnime / AniWatch family (hianime.to y mirrors).

Flujo ajax:
  search → anime id → episode list → servers → sources → link
  → hosters si es embed, o m3u8 directo
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import tmdb_titles

_MIRRORS = [
    "https://hianime.nz",
    "https://hianime.sx",
    "https://hianime.to",
    "https://aniwatchtv.to",
    "https://kaido.to",
]
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 4


def _headers(ref: str = "", ajax: bool = False) -> Dict[str, str]:
    h = {
        "User-Agent": _UA,
        "Accept": "application/json, text/javascript, */*; q=0.01" if ajax else "text/html,*/*",
        "Accept-Language": "en-US,en;q=0.9,es;q=0.5",
        "X-Requested-With": "XMLHttpRequest" if ajax else "XMLHttpRequest",
    }
    if ref:
        h["Referer"] = ref
        h["Origin"] = ref.rstrip("/")
    return h


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(_headers())
    return s


def _tmdb_titles(tmdb_id: str, is_tv: bool) -> List[str]:
    return tmdb_titles(tmdb_id, is_tv, langs=("en-US",))[:2]


def _ajax(sess: requests.Session, base: str, path: str) -> Any:
    url = f"{base}{path}"
    try:
        r = sess.get(url, headers=_headers(base + "/", ajax=True), timeout=_TIMEOUT)
        if r.status_code != 200:
            return None
        ct = (r.headers.get("content-type") or "").lower()
        if "json" in ct or r.text[:1] in ("{", "["):
            return r.json()
        return r.text
    except Exception as exc:
        print(f"[HIANIME] ajax fail {path}: {exc}", flush=True)
        return None


def _search(sess: requests.Session, base: str, query: str) -> Optional[str]:
    """Devuelve animeId (data-id) si se encuentra."""
    # suggest
    data = _ajax(sess, base, f"/ajax/search/suggest?keyword={quote(query)}")
    html = ""
    if isinstance(data, dict):
        html = data.get("html") or data.get("content") or ""
    elif isinstance(data, str):
        html = data
    if html:
        m = re.search(r'data-id=["\'](\d+)["\']', html)
        if m:
            return m.group(1)
        m = re.search(r'/watch/[^"\']*?-(\d+)\b', html)
        if m:
            return m.group(1)
    # página de search
    try:
        r = sess.get(
            f"{base}/search?keyword={quote(query)}",
            headers=_headers(base + "/"),
            timeout=_TIMEOUT,
        )
        m = re.search(r'/watch/[^"\']+-(\d+)\b', r.text or "")
        if m:
            return m.group(1)
        m = re.search(r'data-id=["\'](\d+)["\']', r.text or "")
        if m:
            return m.group(1)
    except Exception:
        pass
    return None


def _episode_server_id(sess: requests.Session, base: str, anime_id: str, episode: int) -> Optional[str]:
    data = _ajax(sess, base, f"/ajax/episode/list/{anime_id}")
    html = ""
    if isinstance(data, dict):
        html = data.get("html") or ""
    elif isinstance(data, str):
        html = data
    if not html:
        return None
    # data-id on episode anchors; match episode number
    for m in re.finditer(
        r'data-id=["\'](\d+)["\'][^>]*data-number=["\'](\d+)["\']|data-number=["\'](\d+)["\'][^>]*data-id=["\'](\d+)["\']',
        html,
        re.I,
    ):
        if m.group(2) and int(m.group(2)) == int(episode):
            return m.group(1)
        if m.group(3) and int(m.group(3)) == int(episode):
            return m.group(4)
    # fallback: nth episode link
    ids = re.findall(r'data-id=["\'](\d+)["\']', html)
    if ids and 1 <= int(episode) <= len(ids):
        return ids[int(episode) - 1]
    return ids[0] if ids else None


def _source_links(sess: requests.Session, base: str, ep_id: str) -> List[str]:
    """servers → sources → link."""
    servers = _ajax(sess, base, f"/ajax/episode/servers?episodeId={ep_id}")
    html = ""
    if isinstance(servers, dict):
        html = servers.get("html") or ""
    server_ids = re.findall(r'data-id=["\'](\d+)["\']', html or "")
    if not server_ids:
        # a veces episodeId sirve directo
        server_ids = [ep_id]

    links: List[str] = []
    for sid in server_ids[:6]:
        src = _ajax(sess, base, f"/ajax/episode/sources?id={sid}")
        if not isinstance(src, dict):
            continue
        link = (src.get("link") or src.get("url") or "").strip()
        if link.startswith("http"):
            links.append(link)
    return list(dict.fromkeys(links))


def _to_streams(embeds: List[str], ref: str) -> List[str]:
    from streams.providers.hosters import resolve_embeds

    def playable(url):
        return "test-streams.mux.dev" not in url.lower()

    direct = [
        url for url in embeds if playable(url)
        and (".m3u8" in url.lower() or url.lower().split("?")[0].endswith(".mp4"))
    ]
    return list(dict.fromkeys(direct)) or resolve_embeds(embeds, referer=ref, accept=playable)


def _resolve(content_id: str, *, is_tv: bool, episode: int = 1) -> Dict[str, Any]:
    cid = (content_id or "").strip()
    titles = _tmdb_titles(cid, is_tv) if cid.isdigit() else [cid]
    titles = [t for t in titles if t]
    if not titles:
        return empty_result("hianime", error="hianime_needs_title")

    print(f"[HIANIME] resolve q={titles!r} ep={episode}", flush=True)
    sess = _session()

    for base in _MIRRORS:
        anime_id = None
        for q in titles:
            anime_id = _search(sess, base, q)
            if anime_id:
                break
        if not anime_id:
            continue
        print(f"[HIANIME] anime_id={anime_id} base={base}", flush=True)
        ep_id = _episode_server_id(sess, base, anime_id, episode if is_tv else 1)
        if not ep_id:
            print(f"[HIANIME] no episode id for ep={episode}", flush=True)
            continue
        embeds = _source_links(sess, base, ep_id)
        if not embeds:
            print(f"[HIANIME] no source links", flush=True)
            continue
        print(f"[HIANIME] embeds={len(embeds)}", flush=True)
        streams = _to_streams(embeds, base + "/")
        if streams:
            st = "mp4" if streams[0].lower().split("?")[0].endswith(".mp4") else "hls"
            return ok_result(
                "hianime",
                streams[0],
                stream_type=st,
                candidates=streams,
                ref_url=base + "/",
            )
    return empty_result("hianime", error="hianime_no_stream", ref_url=_MIRRORS[0] + "/")


class HiAnimeProvider(BaseProvider):
    name = "hianime"
    langs = ("en",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False, episode=1)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, episode=episode)
