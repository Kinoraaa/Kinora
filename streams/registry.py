"""
Registro de providers y cadenas por idioma.

Política (no mezclar audio):
  • es-MX/es-ES → videoapi → cuevana → … (sin anime)
  • en          → vidsrc → twoembed → vidfast
  • anime only  → animeflv (ES) / hianime (EN) antepuestos si is_anime

Añadir un provider:
  1. streams/providers/mi_provider.py  (clase name + langs + resolve_*)
  2. Registrarlo en _BUILTIN y en CHAINS abajo.
"""
from __future__ import annotations
import json
import math
import time
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import closing

from streams.episode_files import other_episode
from streams import cancel as _cancel

import os
import re
import threading
from typing import Any, Dict, Iterable, List, Optional

from streams import provider_metrics, quality
from streams.audio import ORIGINAL, family, original_language, serves
from streams.base import BaseProvider, empty_result
from streams.concurrent_lookup import probes
from streams.iframes import embed_url
from streams.stream_type import stream_type_for
from streams.validate import is_bad_stream_url

# Shared across requests: a burst of distinct titles must not create 16 threads each.
# La reproducción interactiva tiene sus propios hilos para que la precarga
# no ocupe sus plazas.
_PROVIDER_WORKERS = max(1, int(os.environ.get("STREAM_PROVIDER_WORKERS", "32")))
_PROVIDER_POOL = ThreadPoolExecutor(max_workers=_PROVIDER_WORKERS, thread_name_prefix="provider")
_PREFETCH_PROVIDER_WORKERS = min(4, max(1, _PROVIDER_WORKERS // 4))
_PREFETCH_PROVIDER_POOL = ThreadPoolExecutor(
    max_workers=_PREFETCH_PROVIDER_WORKERS, thread_name_prefix="prefetch-provider",
)


# `n1mwq` ya resuelve de verdad (pelisforte → mp4.nu → okhd), así que sale de la
# lista experimental; cinejoy/yapgrid siguen caídos y necesitan activarse a mano.
#
# EN caídos en origen (2026-12): `vidfast` (su API /p/muh devuelve 404, enc-dec
# aún no publica el flujo nuevo), `vidlink` (el carril MP4 responde 429 a
# clientes no-navegador y el único alternativo es DASH), `aether` (la API LUL
# contesta "All LUL sources are offline (HTTP 429)") y `vidapi` (el API ya
# responde con nextgencloudfabric.com y publica `cast_urls`, pero el CDN de la
# playlist devuelve el 403 de Cloudflare). No gastan presupuesto de la cadena
# salvo que se pidan con STREAM_EXPERIMENTAL_PROVIDERS.
# cuevana4: cuevana3o/ai/4 redirigen a cuevana3y.lat, que da 403 a todo cliente
# que no sea un navegador (dic-2026); gastaba 10 s por búsqueda sin servir nada.
_EXPERIMENTAL_PROVIDERS = {"cinejoy", "yapgrid", "vidfast", "vidlink", "aether", "vidapi", "videasy", "cuevana4"}
_LEGACY_BACKUPS = {"unlimplay", "playlatinsrc", "vidsrc", "ythd", "hnembed", "twoembed"}
# Responden desde una IP residencial pero no desde la VM (dic-2026): siempre al
# final de la cadena, aunque el ranking los vea sanos en otra red.
# TeleLatino: MPEG-TS con H.265 que solo sale por nuestro proxy y que algunos
# navegadores no abren. Contesta muy rápido y, si fuera delante, cortaría a los demás.
_LAST_RESORT = ("telelatino", "playlatinsrc", "vixsrc")
# MPEG-TS progresivo: el navegador no sabe cuánto dura ni puede adelantarlo. Aunque
# dé 1080p en un segundo, solo sirve si no hay otra cosa.
_NO_SEEK_PROVIDERS = frozenset({"telelatino"})
# Dan 1080p casi siempre (censo de 2027-01): son los únicos por los que se retrasa a uno
# de menos calidad. En latino casi todo es 720p, y esperar a ciegas costaba un segundo
# para mejorar uno de cada diez títulos.
_FULL_HD_PROVIDERS = frozenset({"jtgflix", "cinemaos", "redecanais"})
_VIDSRC_FAMILY = frozenset({"vidsrc", "ythd", "hnembed", "twoembed"})


def _enabled_chain(chain):
    enabled = {name.strip() for name in os.environ.get("STREAM_EXPERIMENTAL_PROVIDERS", "").split(",")}
    return [name for name in chain if name not in _EXPERIMENTAL_PROVIDERS or name in enabled]


def _es_chain() -> List[str]:
    # Latino. Animeflv NO va aquí (solo si is_anime=True en chain_for_lang).
    chain = [
        "manual",
        # Cinebetix (misma sesión bx_web que Epic TV): VOD latino por TMDB.
        "cinebetix",
        # Bettix Full FHD (catálogo propio de Cinebetix, ~42.000 títulos por TMDB).
        # Sigue detrás de KINORA_BETTIXFULLHD_VOD_ENABLED hasta validarlo en vivo.
        "bettixfullhd",
        # Fase 4: BRFlix (portugués), KingRed (Firebase anónimo) y HDFull.
        "kingred",
        "hdfull",
        "videoapi",
        "cuevana4",
        "seriesmetro",
        "smartpelis",
        "embed69",
        "cuevana2",
        "cuevana3",
        "unlimplay",
        "pelisplus",
        "cinecalidad",
        "cinebel",
        "poseidonhd",
        "cuevana",
        "moviedays",
        "lamovie",
        # TeleLatino (portal latinotvod): MPEG-TS H.265 en latino, con prueba de
        # 3 días por aparato. Va después de los catálogos grandes.
        "telelatino",
        "n1mwq",
        "sololatino",
        "pelisserieshoy",
        # RetroTVE: catálogo retro (series y películas) con SendVid/YourUpload.
        "retrotve",
        # videovoe.com: índice de VOE (resuelve el embed, el CDN va atado a la IP).
        "videovoe",
        # fastream.to: archivo de episodios doblados (HLS propio, sin navegador).
        "fastream",
        "yapgrid",
        "playlatinsrc",
        "seriesgod",
        # Doramas asiáticos doblados al latino (solo series).
        "doramasyt",
        # Cine clásico subido a VK Video y OK.ru: último recurso, solo películas.
        "vkvideo",
        "okru",
    ]
    ulp = (os.environ.get("ENABLE_UNLIMPLAY") or "1").lower()
    if ulp in ("0", "false", "no", "off"):
        chain = [p for p in chain if p != "unlimplay"]
    if (os.environ.get("CINEPRO_BASE_URL") or "").strip():
        chain.append("cinepro")
    return _enabled_chain(chain)


def _en_chain() -> List[str]:
    # vidrift (Orion HLS) + vidzee + vixsrc (playlist firmada con token/expires/asn).
    # videoapi NO va aquí: solo tiene audio latino.
    # vidsrc/ythd/hnembed/twoembed = familia vs_src (a veces 403 desde DC).
    chain = [
        "manual",
        "cinejoy",
        "yapgrid",
        "vidrift",
        "vidup",
        "hexa",
        # App Castle (api.hlowb.com): solo la pista inglesa; valida el título.
        "castletv",
        "vidlink",
        "vidzee",
        # Cinemaos (cinemaos.in, espejo de cinemaos.tech): agrega MovieBox,
        # Bolt y Nxsha por TMDB; solo fuentes con audio inglés (o francés).
        "cinemaos",
        # JtgFlix (jtgflix.xyz): sus servidores Cinezo/Punkflix y VidBolt por
        # TMDB; solo HLS con audio inglés.
        "jtgflix",
        # VidNest (promox.vidnest.fun): varios backends EN en HLS, sin navegador.
        "vidnest",
        # MeowTV (api.meowtv.ru) por TMDB: servidores propios en HLS.
        "meowtv",
        # LookMovie2: catálogo EN con API JSON y manifiesto sin Referer.
        "lookmovie",
        # `videasy` y `aether` salen de la cadena (2026-12): Cloudflare/429 desde
        # la VM, solo gastaban tiempo. Siguen registrados por si vuelven.
        # `vixsrc` da 403 desde la VM y desde WARP: va al final de la cadena
        # (_LAST_RESORT) porque desde una IP residencial sí responde.
        "vidapi",
        "vidmoly",
        "vpn84",
        "vidsrc",
        "ythd",
        "hnembed",
        "twoembed",
        "vidfast",
        # asiaflix no va aquí: es audio coreano, chino o japonés con subtítulos.
        # MegaPlay (megaplay.buzz): anime doblado al inglés, por MyAnimeList; al
        # final porque solo aporta en anime.
        "megaplay",
        # Responde desde una IP residencial pero no desde la VM (403): en
        # ejecución `_LAST_RESORT` lo deja detrás de todos.
        "vixsrc",
        # Cine clásico subido a VK Video y OK.ru: último recurso, solo películas.
        "vkvideo",
        "okru",
    ]
    if (os.environ.get("CINEPRO_BASE_URL") or "").strip():
        chain.append("cinepro")
    # Addons Stremio (protocolo HTTP por IMDb): sin addons configurados no entra.
    if (os.environ.get("STREMIO_ADDONS") or "").strip():
        chain.append("stremio")
    return _enabled_chain(chain)


def _es_es_chain() -> List[str]:
    """Castellano (España): solo sitios que rotulan el audio de cada enlace.

    videoapi, cinecalidad, pelisplus, cinebel, n1mwq, unlimplay y sololatino no lo
    dicen y son latinos: en dic-2026 daban dos de cada tres «castellanos».
    """
    chain = [
        "kingred",
        "hdfull",
        "tioplus",
        "seriesmetro",
        "seriesgod",
        "cuevana4",
        "pelisserieshoy",
        "cuevana",
        "embed69",
        "cuevana2",
        "cuevana3",
        "moviedays",
        "lamovie",
        "playlatinsrc",
        "videovoe",
        "fastream",
        "yapgrid",
        # Cine clásico subido a VK Video y OK.ru: último recurso, solo películas.
        "vkvideo",
        "okru",
        # Solo series de origen español (lo filtra el propio provider).
        "smartpelis",
    ]
    return _enabled_chain(chain)


def _sub_chain() -> List[str]:
    """Audio original con subtítulos en español: reserva de latino y castellano."""
    return [
        "kingred", "hdfull", "embed69", "seriesmetro", "cuevana", "cuevana2", "cuevana3", "seriesgod",
        "tioplus", "moviedays", "lamovie", "videovoe", "doramasyt",
    ]


def _de_chain() -> List[str]:
    """Alemán: anime de AniWorld y catálogo general de DeVideoSrc."""
    return ["aniworld", "devideosrc", "vkvideo", "okru"]


def _fr_chain() -> List[str]:
    # Solo los que declaran francés. Los de inglés y videoapi (latino) nunca podían
    # dar este audio: la web los rechazaba y la app los ponía en otro idioma.
    # voiranime = anime VOSTFR/VF (audio japonés + subtítulos FR) en HLS.
    chain = ["wiflix", "frenchstream", "frembed", "voiranime", "cinemaos", "yapgrid", "vidlink", "vidapi"]
    if (os.environ.get("CINEPRO_BASE_URL") or "").strip():
        chain.append("cinepro")
    return _enabled_chain(chain)


def _pt_chain() -> List[str]:
    # BRFlix (brflix.lat), Pobreflix (pobreflixz.live → watchplay.shop) y
    # Redecanais (redecanais.id): doblaje portugués (PT-BR) por TMDB, con CDN
    # directos (Redecanais exige las cabeceras de su service worker, va por proxy).
    # Si no hay doblaje, la cadena sigue y `audio.fallback_for` deja el audio
    # original con subtítulos en portugués. Pomfy va detrás: solo sirve los
    # títulos que tiene en Flyfile (~1 de cada 5).
    chain = ["brflix", "pobreflix", "redecanais", "pomfy", "yapgrid", "vidlink", "vidapi"]
    if (os.environ.get("CINEPRO_BASE_URL") or "").strip():
        chain.append("cinepro")
    return _enabled_chain(chain)


# Claves canónicas de audio (no subtítulos)
CHAINS: Dict[str, List[str]] = {
    "es": _es_chain(),       # alias de es-MX (Latino)
    "es-MX": _es_chain(),    # Español latino
    "es-ES": _es_es_chain(), # Castellano
    "sub": _sub_chain(),     # Subtitulado
    "en": _en_chain(),
    "fr": _fr_chain(),
    "de": _de_chain(),
    "pt": _pt_chain(),
    "pt-BR": _pt_chain(),
    # Audio original, para ponerle subtítulos externos. No se ofrece como idioma.
    ORIGINAL: ["asiaflix", *_en_chain()],
}


# Idiomas ofrecidos en el selector del player (orden UI)
AUDIO_LANGS: List[Dict[str, str]] = [
    {"code": "es-MX", "label_es": "Español (Latino)", "label_en": "Spanish (Latin)"},
    {"code": "es-ES", "label_es": "Español (Castellano)", "label_en": "Spanish (Spain)"},
    {"code": "en", "label_es": "English", "label_en": "English"},
    {"code": "fr", "label_es": "Français", "label_en": "French"},
    {"code": "de", "label_es": "Alemán", "label_en": "German"},
    {"code": "pt-BR", "label_es": "Português", "label_en": "Portuguese"},
]


def normalize_audio_lang(lang: Optional[str]) -> str:
    """Normaliza query lang → clave de CHAINS."""
    s = (lang or "es-MX").strip().lower().replace("_", "-")
    if s in ("es-mx", "es-419", "es-lat", "es-la", "latino", "lat"):
        return "es-MX"
    if s in ("es-es", "es-es", "castellano", "spain", "es-eu"):
        return "es-ES"
    if s in ("es", "spa", "spanish"):
        return "es-MX"  # por defecto latino
    if s.startswith("en"):
        return "en"
    if s.startswith("fr"):
        return "fr"
    if s.startswith("de"):
        return "de"
    if s in ("pt-br", "pt-br", "ptbr", "br"):
        return "pt-BR"
    if s.startswith("pt"):
        return "pt-BR"
    return s if s in CHAINS else "es-MX"


def chain_for_lang(lang: str, *, is_anime: bool = False) -> List[str]:
    """Cadena por idioma. No mezclar audio entre familias.

    - es-MX / es-ES: solo los que dan ese español exacto (+ anime si is_anime)
    - en: solo providers EN (+ hianime si is_anime). Nunca animeflv/animeav1.
    - sub / fr / pt: solo su cadena; sin cruzar a EN ni ES.
    """
    key = normalize_audio_lang(lang)
    # Una cadena vacía es a propósito: no se cambia por la latina.
    chain = list(CHAINS.get(key, CHAINS["es-MX"]))
    chain = [p for p in chain if p not in ("animeflv", "hianime", "animeav1")]
    if is_anime:
        if key in ("es", "es-MX"):
            chain = ["animeav1", "latanime", "henaojara"] + chain[:3] + ["animeflv"] + chain[3:]
        elif key == "es-ES":
            chain = ["latanime"] + chain[:3] + ["animeflv"] + chain[3:]
        elif key == "en":
            chain = ["hianime", "anipm"] + chain
        elif key == ORIGINAL:
            # Sin anipm: su master arranca en inglés y aquí se pide el japonés.
            chain = ["hianime"] + chain
        elif key == "sub":
            chain = ["animeav1", "latanime", "henaojara"] + chain[:3] + ["animeflv"] + chain[3:] + ["animeyt", "monoschinos"]
        elif key == "fr":
            chain = ["franime"] + chain
    # Bettix Full FHD sigue apagado hasta validarlo con una cookie bx_web fresca.
    bfhd = (os.environ.get("KINORA_BETTIXFULLHD_VOD_ENABLED") or "0").strip().lower()
    if bfhd in ("", "0", "false", "no", "off"):
        chain = [p for p in chain if p != "bettixfullhd"]
    return chain


def _load_builtin() -> Dict[str, type]:
    """Import perezoso por provider: si uno falla, el resto sigue vivo."""
    mapping = {
        "n1mwq": "streams.providers.n1mwq:N1mwqProvider",
        "cinejoy": "streams.providers.cinejoy:CineJoyProvider",
        "yapgrid": "streams.providers.yapgrid:YapGridProvider",
        "asiaflix": "streams.providers.asiaflix:AsiaflixProvider",
        "candyshop": "streams.providers.candyshop:CandyShopProvider",
        "videoapi": "streams.providers.videoapi:VideoApiProvider",
        "animeflv": "streams.providers.animeflv:AnimeFlvProvider",
        "hianime": "streams.providers.hianime:HiAnimeProvider",
        "cuevana": "streams.providers.cuevana:CuevanaProvider",
        "cuevana4": "streams.providers.cuevana4:Cuevana4Provider",
        "cuevana2": "streams.providers.cuevana2:Cuevana2Provider",
        "cuevana3": "streams.providers.cuevana2:Cuevana3Provider",
        "seriesmetro": "streams.providers.seriesmetro:SeriesMetroProvider",
        "seriesgod": "streams.providers.seriesgod:SeriesGodProvider",
        "pelisplus": "streams.providers.pelisplus:PelisPlusProvider",
        "cinecalidad": "streams.providers.cinecalidad:CineCalidadProvider",
        "cinebel": "streams.providers.cinebel:CineBelProvider",
        "animeav1": "streams.providers.animeav1:AnimeAv1Provider",
        "monoschinos": "streams.providers.monoschinos:MonosChinosProvider",
        "animeyt": "streams.providers.animeyt:AnimeYTProvider",
        "latanime": "streams.providers.latanime:LatanimeProvider",
        "henaojara": "streams.providers.henaojara:HenaoJaraProvider",
        "doramasyt": "streams.providers.doramasyt:DoramasYtProvider",
        "tioplus": "streams.providers.tioplus:TioPlusProvider",
        "moviedays": "streams.providers.moviedays:MovieDaysProvider",
        "lamovie": "streams.providers.lamovie:LaMovieProvider",
        "vixsrc": "streams.providers.vixsrc:VixSrcProvider",
        "vidapi": "streams.providers.vidapi:VidApiProvider",
        "vidfast": "streams.providers.vidfast:VidFastProvider",
        "vpn84": "streams.providers.vpn84:Vpn84Provider",
        "vidup": "streams.providers.vidup:VidUpProvider",
        "hexa": "streams.providers.hexa:HexaProvider",
        "castletv": "streams.providers.castletv:CastleTvProvider",
        "vidzee": "streams.providers.vidzee:VidZeeProvider",
        "vidnest": "streams.providers.vidnest:VidNestProvider",
        "meowtv": "streams.providers.meowtv:MeowTvProvider",
        "megaplay": "streams.providers.megaplay:MegaPlayProvider",
        "anipm": "streams.providers.anipm:AniPMProvider",
        "telelatino": "streams.providers.telelatino:TeleLatinoProvider",
        "videasy": "streams.providers.videasy:VideasyProvider",
        "stremio": "streams.providers.stremio:StremioProvider",
        "vaplayer": "streams.providers.vaplayer:VaPlayerProvider",
        "vidlink": "streams.providers.vidlink:VidLinkProvider",
        "embed69": "streams.providers.embed69:Embed69Provider",
        "sololatino": "streams.providers.sololatino:SoloLatinoProvider",
        "pelisserieshoy": "streams.providers.pelisserieshoy:PelisSeriesHoyProvider",
        "smartpelis": "streams.providers.smartpelis:SmartPelisProvider",
        "playlatinsrc": "streams.providers.playlatinsrc:PlayLatinProvider",
        "vidsrc": "streams.providers.vidsrc:VidSrcProvider",
        "vidmoly": "streams.providers.vidmoly:VidmolyProvider",
        "ythd": "streams.providers.ythd:YthdProvider",
        "hnembed": "streams.providers.hnembed:HnEmbedProvider",
        "twoembed": "streams.providers.twoembed:TwoEmbedProvider",
        "vidrift": "streams.providers.vidrift:VidRiftProvider",
        "aether": "streams.providers.aether:AetherProvider",
        "frenchstream": "streams.providers.frenchstream:FrenchStreamProvider",
        "frembed": "streams.providers.frembed:FrembedProvider",
        "wiflix": "streams.providers.wiflix:WiflixProvider",
        "aniworld": "streams.providers.aniworld:AniWorldProvider",
        "devideosrc": "streams.providers.devideosrc:DeVideoSrcProvider",
        "franime": "streams.providers.franime:FranimeProvider",
        "voiranime": "streams.providers.voiranime:VoiranimeProvider",
        "unlimplay": "streams.providers.unlimplay:UnlimPlayProvider",
        "cinepro": "streams.providers.cinepro:CineProProvider",
        "poseidonhd": "streams.providers.poseidonhd:PoseidonHdProvider",
        # Índice de VOE (películas y series con audio latino/castellano).
        "videovoe": "streams.providers.videovoe:VideoVoeProvider",
        # Archivo xupload con episodios latinos (Hora de Aventura, Malcolm…).
        "fastream": "streams.providers.fastream:FastreamProvider",
        "vkvideo": "streams.providers.vkvideo:VkVideoProvider",
        "okru": "streams.providers.okru:OkRuProvider",
        # LookMovie2: API JSON propia, audio original y HLS con CORS abierto.
        "lookmovie": "streams.providers.lookmovie:LookMovieProvider",
        # Subidas propias (VOE/Filemoon) mapeadas a mano por TMDB id.
        "manual": "streams.providers.manual:ManualUploadsProvider",
        # Cinebetix VOD (cookie bx_web de Epic TV) para la cadena latina.
        "cinebetix": "streams.providers.cinebetix:CinebetixProvider",
        # Bettix Full FHD: catálogo propio de Cinebetix por TMDB (MP4 firmado).
        "bettixfullhd": "streams.providers.bettixfullhd:BettixFullHDProvider",
        # Fase 4: VOD nuevo por TMDB.
        "brflix": "streams.providers.brflix:BrflixProvider",
        "pobreflix": "streams.providers.pobreflix:PobreflixProvider",
        "redecanais": "streams.providers.redecanais:RedecanaisProvider",
        "cinemaos": "streams.providers.cinemaos:CinemaosProvider",
        "jtgflix": "streams.providers.jtgflix:JtgflixProvider",
        "pomfy": "streams.providers.pomfy:PomfyProvider",
        "kingred": "streams.providers.kingred:KingRedProvider",
        "hdfull": "streams.providers.hdfull:HDFullProvider",
        "retrotve": "streams.providers.retrotve:RetroTVEProvider",
    }
    out: Dict[str, type] = {}
    SKIPPED.clear()
    for name, path in mapping.items():
        mod_name, cls_name = path.split(":")
        try:
            mod = __import__(mod_name, fromlist=[cls_name])
            out[name] = getattr(mod, cls_name)
        except Exception as exc:  # noqa: BLE001
            SKIPPED.append(name)
            print(f"[providers] SKIP {name}: {type(exc).__name__}: {exc}", flush=True)
    print(f"[providers] loaded={list(out.keys())}", flush=True)
    return out


_BUILTIN: Optional[Dict[str, type]] = None
# Los que no cargaron: la app de escritorio no acepta un paquete con alguno (engine --probar).
SKIPPED: List[str] = []
_builtin_lock = threading.Lock()
_instances: Dict[str, Any] = {}


def _builtin() -> Dict[str, type]:
    global _BUILTIN
    if _BUILTIN is not None:
        return _BUILTIN
    with _builtin_lock:
        if _BUILTIN is None:
            _BUILTIN = _load_builtin()
        return _BUILTIN


def get_provider(name: str):
    name = (name or "").lower().strip()
    if name not in _instances:
        try:
            cls = _builtin().get(name)
        except Exception as exc:  # noqa: BLE001
            print(f"[providers] _builtin() error: {type(exc).__name__}: {exc}", flush=True)
            return None
        if cls is None:
            return None
        try:
            _instances[name] = cls()
        except Exception as exc:  # noqa: BLE001
            print(f"[providers] init {name} fail: {type(exc).__name__}: {exc}", flush=True)
            return None
    return _instances[name]


def list_providers() -> List[Dict[str, Any]]:
    out = []
    for name, cls in _builtin().items():
        inst = get_provider(name)
        out.append(
            {
                "name": name,
                "langs": list(getattr(inst, "langs", ())),
                "enabled_es": name in CHAINS.get("es", []),
                "enabled_en": name in CHAINS.get("en", []),
                "enabled_fr": name in CHAINS.get("fr", []),
            }
        )
    return out


def lang_from_source(source: str) -> str:
    s = (source or "").lower().strip()
    registry = _builtin()
    provider = registry.get(s) or registry.get(normalize_source(s))
    langs = getattr(provider, "langs", ())
    lang = normalize_audio_lang(langs[0]) if langs else "es-MX"
    return "es" if lang.startswith("es-") else lang


def normalize_source(source: str) -> str:
    s = (source or "").lower().strip()
    aliases = {
        "en": "vidsrc", "english": "vidsrc", "eng": "vidsrc",
        "vidapi": "vidapi", "vaplayer.ru": "vidapi", "brightpath": "vidapi",
        "vixsrc": "vixsrc", "vix": "vixsrc",
        "vidzee": "vidzee",
        "vidnest": "vidnest", "vidnest.fun": "vidnest", "promox": "vidnest",
        "vidfast": "vidfast",
        "vpn84": "vpn84", "player.vpn84.xyz": "vpn84",
        "sololatino": "sololatino", "seriesmetro": "sololatino", "seriesgod": "seriesgod", "cinecalidad": "cinecalidad", "cinebel": "cinebel", "animeav1": "animeav1", "animeav": "animeav1", "monoschinos": "monoschinos", "monos": "monoschinos", "animeyt": "animeyt", "latanime": "latanime", "lata": "latanime", "henaojara": "henaojara", "henao": "henaojara", "doramasyt": "doramasyt", "doramas": "doramasyt",
        "pelisser": "pelisserieshoy", "pelismart": "smartpelis",
        "pelisplus": "pelisplus", "pelisplushd": "pelisplus", "pelis+": "pelisplus",
        "lamovie": "lamovie", "moviedays": "moviedays", "md": "moviedays",
        "vaplayer": "vaplayer", "va": "vaplayer",
        "vidlink": "vidlink", "vlink": "vidlink",
        "videoapi": "videoapi", "videoapi.la": "videoapi", "vimeos": "videoapi",
        "animeflv": "animeflv", "flv": "animeflv",
        "hianime": "hianime", "aniwatch": "hianime", "zoro": "hianime",
        "embed69": "embed69",
        "playlatinsrc": "playlatinsrc", "playlatin": "playlatinsrc",
        "latinsrc": "playlatinsrc", "latino": "playlatinsrc",
        "unlimplay": "unlimplay", "ulp": "unlimplay",
        "vidsrc": "vidsrc",
        "ythd": "ythd", "ythd.org": "ythd",
        "hnembed": "hnembed", "hnembed.cc": "hnembed",
        "vidrift": "vidrift", "vidrift.in": "vidrift",
        "frenchstream": "frenchstream", "french-stream": "frenchstream", "fstream": "frenchstream",
        "wiflix": "wiflix", "wiflix.tv": "wiflix", "coflix": "wiflix",
        "voiranime": "voiranime", "voiranime.rip": "voiranime", "vn": "voiranime",
        "ansembed": "voiranime", "ansembed.net": "voiranime", "voembed": "voiranime",
        "meowtv": "meowtv", "meowtv.ru": "meowtv",
        "megaplay": "megaplay", "megaplay.buzz": "megaplay", "anipm": "anipm", "anipm.pk": "anipm",
        "telelatino": "telelatino", "tltv": "telelatino", "latinotvod": "telelatino",
        "dcs.xifhzu.com": "telelatino",
        "fastream": "fastream", "fastream.to": "fastream",
        "2embed": "twoembed",
        "asiaflix": "asiaflix", "asiaflix.in": "asiaflix",
        "vidmoly": "vidmoly",
        "vkvideo": "vkvideo", "vkvideo.ru": "vkvideo", "vk.video": "vkvideo", "vk.com": "vkvideo", "vk": "vkvideo",
        "okru": "okru", "ok.ru": "okru", "ok": "okru",
        "retrotve": "retrotve", "retro": "retrotve", "retrotve.com": "retrotve",
        "brflix": "brflix", "brflix.lat": "brflix",
        "pobreflix": "pobreflix", "pobreflixz": "pobreflix", "pobreflixz.live": "pobreflix",
        "watchplay": "pobreflix", "watchplay.shop": "pobreflix",
        "redecanais": "redecanais", "redecanais.id": "redecanais",
        "cinemaos": "cinemaos", "cinemaos.tech": "cinemaos", "cinemaos.in": "cinemaos",
        "jtgflix": "jtgflix", "jtgflix.xyz": "jtgflix",
        "pomfy": "pomfy", "pomfy.my": "pomfy", "pomfy.stream": "pomfy",
    }
    if s in aliases:
        return aliases[s]
    if s in _builtin():
        return s
    return (CHAINS.get("es-MX") or CHAINS.get("es") or ["videoapi"])[0]


def _ids_for_provider(pname: str, content_id: str, alt_id: Optional[str]) -> List[str]:
    """Algunos providers piden IMDb (tt…), otros TMDB numérico."""
    cid = str(content_id).strip()
    alt = str(alt_id).strip() if alt_id else ""
    ids: List[str] = []

    def add(x: str) -> None:
        if x and x not in ids:
            ids.append(x)

    if pname == "devideosrc":
        add(cid if cid.startswith("tt") else alt)
    elif pname in ("unlimplay", "pelisserieshoy"):
        # Preferir IMDb cuando el reproductor acepta ese identificador.
        if alt.startswith("tt"):
            add(alt)
        if cid.startswith("tt"):
            add(cid)
        add(cid)
        if alt:
            add(alt)
    elif pname in ("vaplayer", "stremio", "vpn84"):
        # El addon Stremio busca por IMDb; el tmdb numérico es el último recurso.
        if cid.startswith("tt"):
            add(cid)
        if alt.startswith("tt"):
            add(alt)
        add(cid)
        if alt:
            add(alt)
    elif pname in (
        "henaojara",
        "doramasyt",
        "animeflv",
        "animeav1",
        "monoschinos",
        "animeyt",
        "hianime",
        "aether",
        "vidlink",
        "vidmoly",
        "videoapi",
        "vidapi",
        "vixsrc",
        "vidzee",
        "vidfast",
        "vidup",
        "hexa",
        "castletv",
        "videasy",
        "vidrift",
        "frenchstream",
        "frembed",
        "wiflix",
        "aniworld",
        "voiranime",
        "moviedays",
        "lamovie",
        "pelisplus",
        "cinecalidad",
        "cinebel",
        "seriesmetro",
        "smartpelis",
        "seriesgod",
        "sololatino",
        "yapgrid",
        "cinejoy",
        "cuevana4",
        "cuevana2",
        "cuevana3",
        "asiaflix",
        "telelatino",
        "fastream",
        "videovoe",
        "vkvideo",
        "okru",
        "manual",
        "cinebetix",
        "bettixfullhd",
        "kingred",
        "hdfull",
        "retrotve",
        "cuevana",
        "tioplus",
        "latanime",
        "n1mwq",
        "poseidonhd",
        "vidnest",
        "meowtv",
        "megaplay",
        "anipm",
        "brflix",
        "pobreflix",
        "redecanais",
        "cinemaos",
        "jtgflix",
        "pomfy",
    ):
        # Solo TMDB numérico: un tt… hace fallar _tmdb_title → *_needs_title
        # y pisa un resultado bueno del id anterior.
        if cid.isdigit():
            add(cid)
        if alt.isdigit():
            add(alt)
        if not ids:
            # último recurso si solo llegó IMDb
            add(cid)
    else:
        add(cid)
        if alt and alt != cid:
            add(alt)
    return ids



# Taxonomía canónica de errores
PROVIDER_DOWN = "ProviderDown"
PROVIDER_BLOCKED = "ProviderBlocked"
# Descanso propio o cupo lleno: no cuenta contra el proveedor ni dice que falte el título.
PROVIDER_BUSY = "ProviderBusy"
TOKEN_EXPIRED = "TokenExpired"
NO_SOURCE = "NoSource"
WRONG_LANGUAGE = "WrongLanguage"

# Circuit breaker por provider: 3 fallos seguidos → fuera 10 min (configurable).
_CIRCUIT: Dict[str, float] = {}
_CIRCUIT_FAILS: Dict[str, int] = {}
_CIRCUIT_LOCK = threading.Lock()
_CIRCUIT_TTL = float(os.environ.get("PROVIDER_CIRCUIT_TTL", "600"))  # 10 min
_CIRCUIT_THRESHOLD = int(os.environ.get("PROVIDER_CIRCUIT_FAILS", "3"))


def _circuit_open(name: str) -> bool:
    with _CIRCUIT_LOCK:
        until = _CIRCUIT.get(name) or 0.0
        return until > time.time()


def _circuit_trip(name: str, cls: str) -> None:
    """Abre el circuito tras fallos transitorios consecutivos."""
    if cls not in (PROVIDER_DOWN, PROVIDER_BLOCKED, "blocked_cf", "timeout"):
        return
    threshold = min(2, _CIRCUIT_THRESHOLD) if name == "animeflv" else _CIRCUIT_THRESHOLD
    cooldown = max(900.0, _CIRCUIT_TTL) if name == "animeflv" else _CIRCUIT_TTL
    with _CIRCUIT_LOCK:
        if _CIRCUIT.get(name, 0.0) > time.time():
            return
        fails = _CIRCUIT_FAILS.get(name, 0) + 1
        if fails >= threshold:
            _CIRCUIT[name] = time.time() + cooldown
            _CIRCUIT_FAILS[name] = 0
            provider_metrics.record_open(name)
            print(
                f"[providers] circuit OPEN {name} {int(cooldown)}s "
                f"({fails} fallos) class={cls}",
                flush=True,
            )
        else:
            _CIRCUIT_FAILS[name] = fails


_NET_STATE = {"at": -1e9, "down": False}
_NET_TTL = 10.0
_DNS_HINTS = ("dnserror", "could not resolve", "name resolution", "getaddrinfo", "nameresolutionerror")


def _looks_like_dns(result: Dict[str, Any]) -> bool:
    blob = f"{result.get('error') or ''} {result.get('error_detail') or ''}".lower()
    return any(hint in blob for hint in _DNS_HINTS)


def network_down(*, probe: bool = True) -> bool:
    """¿El propio servidor se quedó sin red/DNS? (resultado cacheado 10 s).

    Cuando se cae la conexión todos los proveedores fallan a la vez y varios lo
    reportan como "no encontrado": eso no debe decir que el título falta ni
    abrir sus circuitos 10 minutos. Solo resuelve un nombre (TMDB, que Kinora ya
    usa); no envía datos.
    """
    import socket

    now = time.monotonic()
    fresh = now - _NET_STATE["at"] < _NET_TTL
    if fresh or not probe:
        # Sin sonda: solo vale un "sin red" reciente detectado por otro proveedor.
        return fresh and bool(_NET_STATE["down"])
    try:
        socket.getaddrinfo("api.themoviedb.org", 443, type=socket.SOCK_STREAM)
        down = False
    except OSError:
        down = True
    _NET_STATE.update(at=now, down=down)
    if down:
        print("[providers] sin red/DNS en el servidor: los fallos no cuentan contra los proveedores", flush=True)
    return down


def _circuit_answered(name: str) -> None:
    """El sitio contestó (aunque no tenga el título): los fallos dejan de ser seguidos."""
    with _CIRCUIT_LOCK:
        _CIRCUIT_FAILS.pop(name, None)


def _circuit_ok(name: str) -> None:
    with _CIRCUIT_LOCK:
        _CIRCUIT_FAILS.pop(name, None)
        _CIRCUIT.pop(name, None)


def metrics_snapshot():
    names = tuple(_builtin())
    with _CIRCUIT_LOCK:
        now = time.time()
        circuits = {name: _CIRCUIT.get(name, 0.0) > now for name in names}
    return provider_metrics.snapshot(circuits)


# ── Ranking por últimas victorias ────────────────────────────────
# Ratio aciertos/fallos con decaimiento (half-life 6 h) para que un provider
# bueno ayer no tape a uno que funciona hoy. Se guarda junto a la base de datos.
_RANK: Dict[str, List[float]] = {}
_RANK_LOCK = threading.Lock()
_RANK_HALF_LIFE = 6 * 3600.0
_RANK_MIN_SAMPLES = 3.0
_RANK_PATH = None
_RANK_LOADED = False
_RANK_DIRTY = False


def _load_rank() -> None:
    """Llamar bajo _RANK_LOCK, después de que el servidor haya cargado .env."""
    global _RANK_PATH, _RANK_LOADED
    if _RANK_LOADED:
        return
    _RANK_LOADED = True
    configured = (os.environ.get("STREAM_STATS_PATH") or "").strip()
    if configured.lower() in ("0", "off"):
        return
    db = os.environ.get("KINORA_DB") or Path(__file__).resolve().parents[1] / "data" / "kinora.db"
    _RANK_PATH = Path(configured) if configured else Path(db).with_name("stream-provider-stats.json")
    try:
        data = json.loads(_RANK_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict):
        _RANK.update({
            name: stats for name, stats in data.items()
            if isinstance(stats, list) and len(stats) == 3
            and all(isinstance(value, (int, float)) and math.isfinite(value) and value >= 0 for value in stats)
        })


def _save_rank() -> None:
    global _RANK_DIRTY
    with _RANK_LOCK:
        if not _RANK_DIRTY or _RANK_PATH is None:
            return
        temp = _RANK_PATH.with_name(_RANK_PATH.name + ".tmp")
        try:
            _RANK_PATH.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(_RANK, separators=(",", ":")), encoding="utf-8")
            temp.replace(_RANK_PATH)
            _RANK_DIRTY = False
        except OSError:
            pass


def _rank_decay(now: float) -> None:
    for st in _RANK.values():
        dt = now - st[2]
        if dt > 0:
            f = 0.5 ** (dt / _RANK_HALF_LIFE)
            st[0] *= f
            st[1] *= f
            st[2] = now


def _record_outcome(name: str, ok: bool) -> None:
    global _RANK_DIRTY
    if not name:
        return
    with _RANK_LOCK:
        _load_rank()
        now = time.time()
        _rank_decay(now)
        st = _RANK.setdefault(name, [0.0, 0.0, now])
        st[0 if ok else 1] += 1.0
        st[2] = now
        _RANK_DIRTY = True


def _ranked_chain(chain: List[str]) -> List[str]:
    """Fuentes sanas primero, wrappers y fuentes degradadas en reserva."""
    with _RANK_LOCK:
        _load_rank()
        _rank_decay(time.time())
        snap = {k: (v[0], v[1]) for k, v in _RANK.items()}
    primary, backup = [], []
    pinned = [name for name in chain if name == "manual"]
    for name in chain:
        if name == "manual":
            continue
        wins, failures = snap.get(name, (0.0, 0.0))
        total = wins + failures
        if name in _LEGACY_BACKUPS or (total >= _RANK_MIN_SAMPLES and wins / total < 0.25):
            backup.append(name)
            continue
        priority = (wins + 1.0) / (total + 2.0) if total >= _RANK_MIN_SAMPLES else 0.0
        primary.append((name, priority))
    primary.sort(key=lambda item: -item[1])
    ordered = pinned + [name for name, _ in primary] + backup
    return [name for name in ordered if name not in _LAST_RESORT] + [n for n in _LAST_RESORT if n in ordered]


def _lang_mismatch(pname: Optional[str], lang: str) -> bool:
    """El provider declaró idiomas y ninguno es justo el pedido (latino ≠ castellano)."""
    prov = get_provider(pname or "")
    declared = tuple(getattr(prov, "langs", ()) or ())
    if not declared:
        return False
    return not serves(declared, lang)


# Comprueban ellos mismos que el audio es inglés. A los demás, que dan el audio
# original, se les pide que el master lo declare si la obra no se rodó en inglés.
_ENGLISH_VERIFIED = frozenset({"manual", "castletv", "meowtv", "megaplay", "vkvideo", "okru", "cinemaos", "jtgflix", "anipm"})


def _wrong_audio(pname: str, probe, content_id: str, is_tv: bool) -> bool:
    """¿El vídeo suena en otro idioma? Por las pistas del master y el idioma original."""
    lang = _cancel.audio_language.get()
    if lang == "sub" or _cancel.any_audio.get():
        return False
    spoken = probe.audio_langs if probe is not None else ()
    if spoken:
        return family(lang) not in spoken
    if lang != "en" or pname in _ENGLISH_VERIFIED:
        return False
    return original_language(content_id, is_tv) not in ("", "en")


_ERROR_URL = re.compile(r"https?://\S+|\burl: \S+")
# Terminaciones de los errores con nombre propio (`seriesgod_blocked`, `hdfull_busy`…).
_OWN_ERRORS = (
    (("_blocked",), PROVIDER_BLOCKED),
    (("_unavailable", "_page_error", "_request_failed", "_request_error", "_transport"), PROVIDER_DOWN),
    (("_busy", "_rate_limited"), PROVIDER_BUSY),
)


def _has_status(blob: str, *codes: str) -> bool:
    """¿Aparece alguno de esos códigos HTTP suelto? («14031» no contiene un 403)."""
    return re.search(rf"(?<![0-9a-z])(?:{'|'.join(codes)})(?![0-9a-z])", blob) is not None


def _classify_error(err: Optional[str], detail: str = "") -> str:
    """Taxonomía estable de errores para UI y logs: ProviderDown, ProviderBlocked, ProviderBusy, TokenExpired, NoSource."""
    e = (err or "").lower()
    # Sin direcciones: un id, un dominio o una ruta no dicen qué falló.
    blob = _ERROR_URL.sub(" ", e + " " + (detail or "").lower())
    for endings, error_class in _OWN_ERRORS:
        if e.endswith(endings):
            return error_class
    if any(x in blob for x in ("expired", "caducado", "token_expired")):
        return TOKEN_EXPIRED
    if any(x in blob for x in ("challenge", "cloudflare", "cf-", "just a moment", "blocked_cf", "verificando", "forbidden", "providerblocked")) or _has_status(blob, "401", "403", "429"):
        return PROVIDER_BLOCKED
    if e == "resolve_exception" and _has_status(blob, "404", "410"):
        return NO_SOURCE
    if _has_status(blob, "50[234]", "52[0-9]", "530") or any(x in blob for x in ("timeout", "timed out", "deadline", "connection", "refused", "dns", "name resolution", "could not resolve", "resolve_exception", "provider_missing", "providerdown")):
        return PROVIDER_DOWN
    if any(x in blob for x in ("needs_imdb", "needs_tmdb", "needs_id", "not_found", "no_sources", "404", "not_in_catalog", "source_not_found", "dead", "decoy", "not_m3u", "empty", "no_stream", "nosource")):
        return NO_SOURCE
    if e:
        return e
    return NO_SOURCE


# Providers que resuelven por id (TMDB/IMDb) y por tanto no pueden servir
# otra película: no necesitan la verificación por título del ref_url.
_ID_BASED_PROVIDERS = frozenset(
    {
        # cuevana2 valida el TMDbId de la ficha; su URL /episodio/<slug>-1x1 confunde la guardia.
        "cuevana2",
        # cuevana valida el <h1> y el año de la ficha (su <title> es genérico y
        # el guardia la rechazaba aunque fuera la buena).
        "cuevana",
        "cuevana3",
        # animeyt valida el romaji («Sousou no Frieren»), que la guardia no conoce,
        # y anipm la fecha de estreno de la temporada.
        "animeyt",
        "anipm",
        "videoapi",
        "vidsrc",
        "vidmoly",
        "twoembed",
        "vidfast",
        "vidup",
        "hexa",
        "vidlink",
        "vidapi",
        "vixsrc",
        "vidzee",
        "vaplayer",
        "ythd",
        "vidrift",
        "hnembed",
        "aether",
        "videasy",
        "stremio",
        "vpn84",
        "cinepro",
        "unlimplay",
        "pelisserieshoy",
        "devideosrc",
        "frembed",
        # Match estricto propio contra títulos fr-FR: el guard ES/EN daría
        # falso negativo ("Intouchables" vs "Intocable").
        "wiflix",
        # Mapeo manual por TMDB id: el embed no lleva el título en la URL.
        "manual",
        # BRFlix resuelve por TMDB id contra su propio resolvedor (zeus).
        "brflix",
        # Pobreflix resuelve por TMDB id en su reproductor directo (watchplay).
        "pobreflix",
        # Redecanais busca el título por TMDB en su mapa del sitio.
        "redecanais",
        # Cinemaos consulta su API de scrape por TMDB id (el título va como pista).
        "cinemaos",
        # JtgFlix resuelve sus backends por TMDB id (Cinezo/Punkflix y VidBolt).
        "jtgflix",
        # Pomfy resuelve por TMDB id en su propia API.
        "pomfy",
    }
)


def _title_guard_ok(
    pname: str, content_id: str, is_tv: bool, data: Dict[str, Any]
) -> bool:
    """False solo si sabemos que la página de origen es de otro título."""
    if pname in _ID_BASED_PROVIDERS:
        return True
    ref = data.get("ref_url") or data.get("embed_url") or ""
    if not ref or str(ref).startswith("https://vimeos.net"):
        return True
    try:
        from streams.title_match import ref_matches_titles, tmdb_titles

        titles = tmdb_titles(content_id, is_tv)
        if not titles:
            return True
        verdict = ref_matches_titles(titles, ref)
    except Exception as exc:  # noqa: BLE001
        print(f"[providers] title guard skip {pname}: {exc}", flush=True)
        return True
    if verdict is False:
        print(
            f"[providers] {pname} descartado: ref no coincide con el título ({ref[:90]})",
            flush=True,
        )
        return False
    return True


# Usa sus propias sesiones de red, que no pasan por el contador de respuestas.
_UNWATCHED_PROVIDERS = frozenset({"unlimplay"})


def _note_silent_site(pname: str, data: Dict[str, Any], contact) -> None:
    """Un «no lo tengo» sin que el sitio contestara es un sitio caído o bloqueado."""
    if contact.answered:
        data["_contact"] = "answered"
    if (
        contact.answered or not contact.sent or pname in _UNWATCHED_PROVIDERS
        or not data.get("error") or data.get("stream_url")
        or data["error_class"] in (PROVIDER_DOWN, PROVIDER_BLOCKED, PROVIDER_BUSY, TOKEN_EXPIRED)
    ):
        return
    data["_contact"] = "silent"
    data["error_detail"] = f"sin respuesta del sitio ({data['error']})"
    data["error"] = f"{pname}_blocked" if contact.refused else f"{pname}_unavailable"
    data["error_class"] = PROVIDER_BLOCKED if contact.refused else PROVIDER_DOWN


@_cancel.contact_scope
def _try_one_provider(
    pname: str,
    content_id: str,
    alt_id: Optional[str],
    is_tv: bool,
    season: int,
    episode: int,
    accept_url=None,
) -> Dict[str, Any]:
    if _circuit_open(pname):
        print(f"[providers] {pname} circuit-open skip", flush=True)
        return empty_result(pname, error="circuit_open")
    prov = get_provider(pname)
    if prov is None:
        print(f"[providers] {pname} missing/unavailable", flush=True)
        return empty_result(pname, error="provider_missing")

    last = empty_result(pname, error="no_stream")
    iframes = None  # reproductores embebibles de cualquier id probado (último recurso)
    for ident in _ids_for_provider(pname, content_id, alt_id):
        contact = _cancel.watch_contact()
        try:
            if isinstance(prov, BaseProvider):
                data = prov.resolve(ident, is_tv=is_tv, season=season, episode=episode)
            elif is_tv:
                data = prov.resolve_tv(ident, season, episode)
            else:
                data = prov.resolve_movie(ident)
        except Exception as exc:  # noqa: BLE001
            print(f"[providers] {pname}/{ident} excepción: {exc}")
            data = empty_result(pname, error="resolve_exception")
            data["error_detail"] = f"{type(exc).__name__}: {exc}"[:160]
            data["error_class"] = _classify_error("resolve_exception", data["error_detail"])
            last = data
            # fallo transitorio → probar otro id, no matar provider
            continue

        data = data or empty_result(pname, error="no_stream")
        iframes = iframes or data.get("iframes")
        err = data.get("error")
        data["error_class"] = _classify_error(err, data.get("error_detail") or "")
        data["resolved_id"] = ident
        _note_silent_site(pname, data, contact)
        err = data.get("error")
        embeds = [url for url in map(embed_url, contact.embeds) if url]
        if embeds and not str(err).endswith("title_mismatch") and _title_guard_ok(pname, content_id, is_tv, data):
            _cancel.offer_embeds(embeds)

        # No pisar un validation_failed / hoster_empty con needs_title del siguiente id
        if err and last.get("error") in ("validation_failed", "hoster_empty", "no_embeds") and err in (
            "needs_title",
            f"{pname}_needs_title",
            "animeav1_needs_title",
            "pelisplus_needs_title",
            "seriesmetro_needs_title",
            "cinecalidad_needs_title",
        ):
            continue

        if data.get("stream_url") and not err:
            # Validar stream_url y candidatos antes de dar al provider por ganador
            from streams.validate import MediaProbe, validate_stream

            ref = data.get("ref_url") or ""
            stype = data.get("stream_type") or "hls"
            cands = list(data.get("candidates") or [])
            if data["stream_url"] not in cands:
                cands.insert(0, data["stream_url"])

            if accept_url is not None:
                cands = [url for url in cands if isinstance(url, str) and accept_url(url)]
                if not cands:
                    last = empty_result(pname, error="no_direct_source")
                    last["resolved_id"] = ident
                    continue

            from streams.content_guard import check_stream as _content_check, measure_mp4

            # Check the title once, then stop probing duplicate audio alternatives
            # as soon as one fully verified stream is available for that audio.
            if not _title_guard_ok(pname, content_id, is_tv, data):
                data.update(stream_url=None, candidates=[], error="title_mismatch", error_class=NO_SOURCE)
                last = data
                continue
            # De mejor a peor calidad según lo que declare el proveedor en `heights`.
            declared = data.get("heights") or {}
            audio_groups = {}
            for url in quality.sort_links(dict.fromkeys(cands), declared):
                audio = (data.get("audio_by_url") or {}).get(url)
                audio_groups.setdefault(audio, []).append(url)

            def probe_candidate(url):
                probe = MediaProbe()
                ok, error = validate_stream(
                    url, stream_type=stream_type_for(url, stype), ref=ref, probe=probe,
                    headers=data.get("stream_headers") if isinstance(data.get("stream_headers"), dict) else None,
                )
                if not ok:
                    return url, False, False, error
                if pname == "manual":
                    # Subida propia: el dueño ya fijó el TMDB id; estrenos o copias
                    # con otro metraje no deben descartarse por duración.
                    return url, True, True, None
                if is_tv and other_episode(content_id, season, episode, url):
                    return url, True, False, None
                if not subtitled_track(data, url) and _wrong_audio(pname, probe, content_id, is_tv):
                    print(f"[providers] {pname} descartado: audio {probe.audio_langs or 'original'}", flush=True)
                    return url, True, False, WRONG_LANGUAGE
                matches, _, _ = _content_check(
                    url, stream_type=stream_type_for(url, stype), ref=ref, tmdb_id=content_id, is_tv=is_tv,
                    validated_duration=None if is_tv else probe.duration,
                    hls_checked=not is_tv and probe.hls_checked,
                )
                if matches:
                    tracks[url] = probe
                    # En películas ya se midió al comprobar la duración.
                    if is_tv and stream_type_for(url, stype) == "mp4" and not quality.expected(url, declared):
                        measure_mp4(url, ref)
                return url, True, matches, None

            checked: List[str] = []
            had_live = False
            tracks: Dict[str, Any] = {}
            served: Dict[str, quality.LinkPick] = {}
            wrong_language = False
            transient_probe_error = None
            try:
                for candidates in audio_groups.values():
                    # El tipo del primer enlace manda; los del otro tipo son su reserva.
                    first = stream_type_for(candidates[0], stype)
                    same = [url for url in candidates if stream_type_for(url, stype) == first]
                    for batch in (same, [url for url in candidates if url not in same]):
                        pick = quality.LinkPick(batch, declared)
                        try:
                            with closing(probes.results(probe_candidate, batch, ticks=True)) as results:
                                for result in results:
                                    if result is not None:
                                        url, live, matches, error = result
                                        had_live |= live
                                        wrong_language |= error == WRONG_LANGUAGE
                                        if error in (PROVIDER_DOWN, PROVIDER_BLOCKED):
                                            transient_probe_error = error
                                        pick.seen(url, matches, tracks[url].heights if url in tracks else ())
                                    if pick.done():
                                        break
                        finally:
                            # También si la cadena se corta mientras se esperaba uno mejor.
                            if pick.url:
                                checked.append(pick.url)
                                served[pick.url] = pick
                        if pick.url:
                            break
            except _cancel.ChainCancelled:
                if not checked:
                    raise

            if had_live:
                if not checked:
                    data["stream_url"] = None
                    data["candidates"] = []
                    # Otro idioma es «no lo tengo», no un archivo equivocado.
                    data["error"] = "wrong_language" if wrong_language else "wrong_file"
                    data["error_class"] = NO_SOURCE if wrong_language else "wrong_file"
                    last = data
                    continue
                valid_cands = checked

                data["stream_url"] = valid_cands[0]
                data["candidates"] = valid_cands
                data["stream_type"] = stream_type_for(valid_cands[0], stype)
                data["height"] = served[valid_cands[0]].height
                data["quality_by_url"] = {
                    url: {"height": pick.height, "options": pick.options()} for url, pick in served.items()
                }
                data["audio_langs"] = tracks[valid_cands[0]].audio_langs if valid_cands[0] in tracks else ()
                data["sub_langs"] = tracks[valid_cands[0]].sub_langs if valid_cands[0] in tracks else ()
                # Marca que el probe ya se hizo: service no debe repetirlo en serie.
                data["validated"] = True
                _circuit_ok(pname)
                return data

            # Todos los candidatos fallaron probe: se trata como fallo del provider para no ganar con stream muerto
            print(f"[providers] {pname} todos los candidatos fallaron validación, probando siguiente", flush=True)
            data["stream_url"] = None
            data["candidates"] = []
            provider_metrics.record_validation_failure(pname)
            data["error"] = "validation_failed"
            data["error_class"] = transient_probe_error or NO_SOURCE
            last = data
            continue

        if last.get("error") != "no_direct_source":
            last = data
        # needs_id → probar otro ident; no lo tiene o está bloqueado → salir del provider
        if data.get("error") == "not_in_catalog" or data["error_class"] == PROVIDER_BLOCKED:
            break
        # timeout / resolve_exception → reintentar con otro id
        continue
    if iframes and not last.get("iframes"):
        last = dict(last, iframes=iframes)
    return last


_TV_ONLY_PROVIDERS = {"seriesmetro", "seriesgod", "asiaflix", "smartpelis"}
# Providers que sólo resuelven películas: se saltan en series para no gastar hilo.
_MOVIE_ONLY_PROVIDERS = {"poseidonhd", "n1mwq", "vidmoly", "cuevana4", "manual", "vpn84"}
# Sitios que rotulan todo como "Español Latino" sin separar el audio por enlace y
# a veces sirven la versión subtitulada (Pelisplus dio Anatomía según Grey 23x01
# en inglés con subtítulos quemados). Si terminan primero, se espera un poco a
# los que sí filtran por idioma antes de darlos como servidor principal.
_UNVERIFIED_AUDIO_PROVIDERS = frozenset({"pelisplus"})


def _unverified_hold_seconds(lang: str) -> float:
    """Espera máxima por un proveedor con idioma verificado (0 = desactivada)."""
    if str(lang or "").lower() in ("sub", "en", ORIGINAL):
        return 0.0  # ahí el subtitulado no es un error
    if str(lang or "").lower().startswith("pt"):
        # BRFlix tarda 12-20 s en dar un doblaje: el «legendado» de Pobreflix, 2 s.
        return max(0.0, float(os.environ.get("STREAM_SUBTITLED_GRACE_SEC", "8")))
    try:
        return max(0.0, float(os.environ.get("STREAM_UNVERIFIED_HOLD_SEC") or "3"))
    except ValueError:
        return 3.0


def subtitled_track(data, url="") -> bool:
    """Enlace que el proveedor rotula como versión original subtitulada (francés)."""
    label = (data.get("audio_by_url") or {}).get(url or data.get("stream_url")) or data.get("audio") or ""
    return str(label).lower() in ("vostfr", "vo")


def _hold_unverified(ready, held, pending, futs, hold_sec, offered_verified, now=None, subtitled=()):
    """Ordena los candidatos que se ofrecen al reproductor (el primero es el principal).

    Un proveedor sin idioma verificado que termina primero queda retenido mientras
    siga corriendo alguno que sí lo verifica, hasta `hold_sec`. Si en ese tiempo
    llega uno verificado, sale como principal y el retenido queda de reserva.
    Devuelve (a_ofrecer, retenidos, ya_hubo_verificado).
    """
    now = time.monotonic() if now is None else now
    # El subtitulado espera igual: el doblaje, si lo hay, va delante.
    weak = {f for f in ready if futs[f] in _UNVERIFIED_AUDIO_PROVIDERS or f in subtitled}
    held = held + [(now, f) for f in ready if f in weak]
    verified = [f for f in ready if f not in weak]
    offered_verified = offered_verified or bool(verified)
    verified_running = any(futs[f] not in _UNVERIFIED_AUDIO_PROVIDERS for f in pending)
    release = [
        f for at, f in held
        if offered_verified or not verified_running or now - at >= hold_sec
    ]
    held = [(at, f) for at, f in held if f not in release]
    return verified + release, held, offered_verified


def _run_provider(token, pname, content_id, alt_id, is_tv, season, episode, lang="en", accept_url=None):
    """Ejecuta un proveedor dentro del token de su cadena (cancelación cooperativa)."""
    started = time.monotonic()
    provider_token = token
    if not token.cancelled:
        limit = getattr(_builtin().get(pname), "lookup_timeout", None)
        if limit is None:
            limit = max(0.1, float(os.environ.get("STREAM_PROVIDER_ATTEMPT_SEC", "16")))
        deadline = started + limit
        if token.deadline is not None:
            deadline = min(deadline, token.deadline)
        provider_token = _cancel.Token(deadline, parent=token)
    _cancel.set_current(provider_token)
    original = lang == ORIGINAL
    audio_token = _cancel.audio_language.set("en" if original else lang)
    any_token = _cancel.any_audio.set(original)
    result = None
    try:
        _cancel.check()
        options = {"accept_url": accept_url} if accept_url is not None else {}
        result = _try_one_provider(pname, content_id, alt_id, is_tv, season, episode, **options)
        if result.get("error"):
            _cancel.check()
    except _cancel.ChainCancelled:
        result = empty_result(pname, error="cancelled" if token.cancelled else "provider_budget_timeout")
    finally:
        _cancel.set_current(None)
        _cancel.audio_language.reset(audio_token)
        _cancel.any_audio.reset(any_token)
        error = result.get("error") if result else "resolve_exception"
        provider_metrics.record_attempt(pname, round((time.monotonic() - started) * 1000), error)
    contact = result.pop("_contact", None)
    if result.get("error"):
        error_class = result.get("error_class") or _classify_error(result["error"])
        result["error_class"] = error_class
        if contact == "answered" and error_class not in (PROVIDER_DOWN, PROVIDER_BLOCKED):
            _circuit_answered(pname)
        # Sin red en el servidor el fallo no es culpa del proveedor.
        elif not network_down(probe=contact == "silent" or _looks_like_dns(result)):
            _circuit_trip(pname, error_class)
    return result


_BACKUP_SLOTS = threading.BoundedSemaphore(2)


def resolve_backup_provider(*, provider, media, tmdb_id, season, episode, imdb_id, lang):
    """Refresh only the provider selected previously by the main search."""
    if provider not in _builtin() or _lang_mismatch(provider, lang):
        return {}
    if not _BACKUP_SLOTS.acquire(blocking=False):
        return {}
    token = _cancel.Token(time.monotonic() + min(12.0, provider_budget_seconds()))
    try:
        return _run_provider(
            token, provider, tmdb_id, imdb_id,
            media.strip().lower() in ("tv", "serie", "series", "anime"), season, episode, lang,
        )
    finally:
        token.cancel()
        _BACKUP_SLOTS.release()


def collect_iframes(chain, results, limit: int = 3):
    """Reproductores embebibles que dejaron los proveedores, en orden de cadena.

    Un proveedor que solo tiene iframes devuelve error (no gana la carrera): la
    cadena sigue esperando un stream directo y estos solo se usan al final.
    """
    out, first = [], None
    for name in chain:
        for url in (results.get(name) or {}).get("iframes") or ():
            if isinstance(url, str) and url.startswith("https://") and url not in out:
                out.append(url)
                first = first or name
    return out[:limit], first


def provider_budget_seconds() -> float:
    return float(os.environ.get("STREAM_PROVIDER_DEADLINE_SEC", "40"))


def resolve_with_chain(
    *,
    lang: str,
    content_type: str,
    content_id: str,
    season: int = 1,
    episode: int = 1,
    prefer: Optional[str] = None,
    alt_id: Optional[str] = None,
    is_anime: bool = False,
    exclude: Optional[Iterable[str]] = None,
    deadline: Optional[float] = None,
    prefetch: bool = False,
    secondary: bool = False,
    on_candidate=None,
    stopped=None,
    rank=None,
    accept_url=None,
    insist: bool = True,
) -> Dict[str, Any]:
    """
    Providers en paralelo. En cuanto el provider de mayor prioridad con éxito
    termina (y los de mayor prioridad ya fallaron o no existen), devolvemos
    sin esperar a UnlimPlay/CF ni hosters lentos.

    is_anime habilita los proveedores de anime para el idioma solicitado.
    insist: `prefer` gana aunque otro dé más calidad.
    """
    if deadline is None:
        deadline = time.monotonic() + provider_budget_seconds()
    lang = normalize_audio_lang(lang)
    if deadline <= time.monotonic():
        return empty_result("none", error="provider_timeout")
    ct = (content_type or "").lower()
    if ct in ("anime",):
        is_anime = True
    chain = chain_for_lang(lang, is_anime=is_anime)
    # Nadie entra en una cadena cuyo idioma no sirve, aunque se cuele al editarla.
    chain = [name for name in chain if not _lang_mismatch(name, lang)]
    # "Cambiar de proveedor": la cadena puede pedir que se salten los que ya
    # sirvieron el título (el cliente manda la lista en un token firmado).
    if exclude:
        blocked = {str(name) for name in exclude if name}
        chain = [name for name in chain if name not in blocked]
    print(
        f"[providers] chain lang={lang} anime={is_anime} providers={chain}",
        flush=True,
    )
    if not chain:
        print(f"[providers] EMPTY chain for lang={lang} CHAINS_keys={list(CHAINS.keys())}", flush=True)
        return empty_result("none", error="no_providers_for_lang")

    is_tv = (content_type or "").lower() in ("tv", "anime", "serie", "series")
    if not is_tv:
        # Solo-series: en una película responden siempre «tv_only»; ahorra el hilo.
        chain = [name for name in chain if name not in _TV_ONLY_PROVIDERS]
    else:
        # Solo-películas: en series devuelven tv_unsupported sin aportar nada.
        chain = [name for name in chain if name not in _MOVIE_ONLY_PROVIDERS]
    if not chain:
        return empty_result("none", error="no_providers_for_lang")
    results: Dict[str, Dict[str, Any]] = {}

    chain = _ranked_chain(chain)
    if rank is not None:
        chain = rank(chain)
    if prefer and prefer in chain:
        chain = [prefer] + [p for p in chain if p != prefer]
    family_pick = next((name for name in chain if name in _VIDSRC_FAMILY), None)
    # HnEmbed e Ythd llaman al mismo resolver que VidSrc con el mismo ID.
    # TwoEmbed tiene una búsqueda propia que merece probarse como respaldo.
    mirrors = [name for name in chain if name in _VIDSRC_FAMILY
               and (name == "twoembed") != (family_pick == "twoembed")][:1]
    chain = [name for name in chain if name not in _VIDSRC_FAMILY or name == family_pick] + mirrors
    # Recalcular prioridad DESPUÉS del ranking/prefer (antes quedaba obsoleta).
    order = {name: i for i, name in enumerate(chain)}

    def weak(name, res):
        """Lo que va detrás de todo lo demás, tenga la calidad que tenga.

        Audio sin verificar, original subtitulado o un video que no deja adelantar.
        """
        return (subtitled_track(res) or bool(hold_sec) and name in _UNVERIFIED_AUDIO_PROVIDERS
                or name in _NO_SEEK_PROVIDERS)

    def standing(name, res):
        """Puesto: primero el idioma, luego la calidad y al final el orden de la cadena."""
        return weak(name, res), -quality.rank(res.get("height")), order.get(name, 10**9)

    def better_coming():
        """¿Sigue buscando alguno de los que suelen dar 1080p?"""
        return any(futs[future] in _FULL_HD_PROVIDERS for future in pending)

    def best_result():
        """El mejor (puesto, nombre, resultado) de los que ya terminaron bien."""
        found = [
            (standing(name, res), name, res) for name, res in results.items()
            # Con su tipo: sin él, un MPEG-TS por http (TeleLatino) se daba por malo
            # después de haber parado a los demás, y la búsqueda acababa sin nada.
            if res.get("stream_url") and not res.get("error")
            and not is_bad_stream_url(res["stream_url"], res.get("stream_type") or "")
        ]
        return min(found, key=lambda entry: entry[0], default=(None, None, None))

    pool = _PREFETCH_PROVIDER_POOL if prefetch else _PROVIDER_POOL
    workers = _PREFETCH_PROVIDER_WORKERS if prefetch else _PROVIDER_WORKERS
    parent_token = _cancel.current()
    token = _cancel.Token(deadline, parent=parent_token)
    first_success_ts: Optional[float] = None
    # 0 = gana el primero que resuelve con contenido válido (se cancelan los
    # demás). Subir la gracia solo si se quiere favorecer prioridad de cadena.
    # Francés: el catálogo nativo (wiflix) tarda ~4 s y las cadenas EN
    # responden en 1-2 s. Con gracia 0 el más rápido gana y el usuario pide
    # francés, recibe audio inglés. Se le da margen al proveedor FR.
    _grace_default = "4" if str(lang).startswith("fr") else "0"
    GRACE_SEC = float(
        os.environ.get("STREAM_PROVIDER_GRACE_SEC") or _grace_default
    )
    # La primera tanda usa el ranking y el proveedor previo. El resto entra
    # en tandas cortas, con un tope por búsqueda para repartir el pool.
    first_wave = os.environ.get("STREAM_FIRST_WAVE")
    WAVE_SIZE = max(1, int(os.environ.get("STREAM_WAVE_SIZE", "2")))
    default_cap = max(1, int(first_wave)) + WAVE_SIZE if first_wave else 14
    max_pending = max(1, min(workers, int(os.environ.get("STREAM_PROVIDER_PER_LOOKUP") or default_cap)))
    if secondary:
        max_pending = min(max_pending, 4)
    FIRST_WAVE = max(
        1, min(len(chain), max_pending, int(first_wave or "8"))
    )
    WAVE_SEC = max(0, float(os.environ.get("STREAM_WAVE_SEC", "0.35")))
    hold_sec = _unverified_hold_seconds(lang)
    # Candidatos de proveedores sin idioma verificado, retenidos (instante, futuro).
    held: List[Any] = []
    offered_verified = False
    # Por debajo del tope se espera un poco si aún busca uno de `_FULL_HD_PROVIDERS`.
    shortlist = quality.Shortlist()
    best_grace = GRACE_SEC

    futs: Dict[Any, str] = {}
    pending: set = set()
    if on_candidate is not None:
        mirrors = []
    queue = [name for name in chain if name not in mirrors]
    last_launch = time.monotonic()

    def _launch(n: int) -> None:
        nonlocal last_launch
        for _ in range(min(n, max_pending - len(pending))):
            if not queue or token.cancelled:
                break
            pname = queue.pop(0)
            args = (accept_url,) if accept_url is not None else ()
            fut = pool.submit(
                _run_provider, token, pname, content_id, alt_id, is_tv, season, episode, lang, *args
            )
            futs[fut] = pname
            pending.add(fut)
        last_launch = time.monotonic()

    try:
        _launch(FIRST_WAVE)
        best = None

        exit_chain = False
        while (pending or queue or mirrors) and not exit_chain:
            if stopped is not None and stopped():
                break
            if parent_token is not None and parent_token.cancelled and time.monotonic() < deadline:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(
                    f"[providers] deadline agotado pending={len(pending)} sin_lanzar={len(queue)}",
                    flush=True,
                )
                # Recoger futuros YA terminados (p.ej. monoschinos acaba 0.5s tarde)
                for f in list(pending):
                    if f.done():
                        pname = futs[f]
                        try:
                            data = f.result(timeout=0)
                        except Exception as exc:  # noqa: BLE001
                            data = empty_result(pname, error="resolve_exception")
                            data["error_detail"] = str(exc)[:160]
                            data["error_class"] = "resolve_exception"
                        results[pname] = data
                        pending.discard(f)
                # Sin tiempo para esperar más: lo retenido es mejor que nada.
                waiting = shortlist.release(more_coming=False) + [future for _at, future in held]
                for future in waiting if on_candidate is not None else ():
                    data = results[futs[future]]
                    if on_candidate(
                        dict(data, lang=lang, lang_mismatch=_lang_mismatch(data.get("provider"), lang))
                    ):
                        break
                held = []
                break
            if not pending and not queue and mirrors:
                queue.append(mirrors.pop(0))
            if not pending and queue:
                _launch(WAVE_SIZE)
                continue
            can_hedge = queue and len(pending) < max_pending and first_success_ts is None
            wait_budget = min(remaining, 0.25 if on_candidate or secondary or queue or first_success_ts is not None else 2.0)
            settling = shortlist.wait()
            if settling is not None:
                wait_budget = min(wait_budget, settling)
            if can_hedge:
                wait_budget = min(wait_budget, max(0.0, WAVE_SEC - (time.monotonic() - last_launch)))
            done_set, still = wait(
                pending,
                timeout=wait_budget,
                return_when=FIRST_COMPLETED,
            )
            pending = set(still)
            failed_now = False
            for fut in done_set:
                pname = futs[fut]
                try:
                    data = fut.result()
                except Exception as exc:  # noqa: BLE001
                    data = empty_result(pname, error="resolve_exception")
                    data["error_detail"] = str(exc)[:160]
                    data["error_class"] = "resolve_exception"
                results[pname] = data
                valid = bool(data.get("stream_url")) and not data.get("error")
                if valid or data.get("error_class") in (PROVIDER_DOWN, PROVIDER_BLOCKED):
                    _record_outcome(pname, valid)
                if not valid:
                    failed_now = True
            if on_candidate is not None:
                ready = [
                    f for f in sorted(done_set, key=lambda f: order[futs[f]])
                    if results[futs[f]].get("stream_url") and not results[futs[f]].get("error")
                ]
                if hold_sec:
                    ready, held, offered_verified = _hold_unverified(
                        ready, held, pending, futs, hold_sec, offered_verified,
                        subtitled={f for f in ready if subtitled_track(results[futs[f]])},
                    )
                for future in ready:
                    name, data = futs[future], results[futs[future]]
                    shortlist.add(order[name], data.get("height") or 0, future, weak=weak(name, data))
                for future in shortlist.release(more_coming=better_coming()):
                    data = results[futs[future]]
                    if on_candidate(
                        dict(data, lang=lang, lang_mismatch=_lang_mismatch(data.get("provider"), lang))
                    ):
                        exit_chain = True
                        break
            if exit_chain:
                break
            # Refill idle slots while we still need a backup.
            if (queue and len(pending) < max_pending
                    and (failed_now or (on_candidate is not None and done_set) or time.monotonic() - last_launch >= WAVE_SEC)
                    and (on_candidate is not None or not any(
                        r.get("stream_url") and not r.get("error") for r in results.values()
                    ))):
                _launch(WAVE_SIZE)
            if on_candidate is not None:
                continue
            place, winner, best = best_result()
            if best is None:
                continue
            if first_success_ts is None:
                first_success_ts = time.monotonic()
            # El proveedor pedido o el que ya no se puede superar cierran la búsqueda.
            if insist and winner == prefer or not pending:
                break
            unverified, _, position = place
            top = quality.is_top(best.get("height")) and not unverified
            # ¿Queda algún provider MÁS prioritario aún corriendo?
            higher_running = any(order[futs[f]] < position for f in pending)
            best_grace = 0.0
            if higher_running or unverified:
                # Un ganador sin idioma verificado espera algo más a los demás.
                best_grace = max(GRACE_SEC, hold_sec if unverified else 0.0)
            if not top and better_coming():
                best_grace = max(best_grace, quality.chain_grace())
            # Ventana de gracia: no esperar providers lentos.
            if time.monotonic() - first_success_ts >= best_grace:
                print(
                    f"[providers] elegido {winner} tras {best_grace}s de gracia; "
                    f"se cancelan {len(pending)} en marcha.",
                    flush=True,
                )
                break

        # Re-evaluar best tras recoger futuros tardíos al deadline
        _, winner, best = best_result()

        if best is not None:
            # Listo: cancelar el resto y salir SIN esperar a los lentos (early exit real)
            for f in list(pending):
                f.cancel()

            tried = []
            for name in chain:
                if name not in results:
                    tried.append({"source": name, "error": "cancelled", "error_class": "cancelled"})
                    continue
                res = results[name]
                tried.append(
                    {
                        "source": name,
                        "id": res.get("resolved_id"),
                        "error": res.get("error"),
                        "error_class": res.get("error_class")
                        or _classify_error(res.get("error")),
                    }
                )
            best["tried"] = tried
            best["lang"] = lang
            provider_metrics.record_win(winner)
            best["lang_mismatch"] = _lang_mismatch(best.get("provider"), lang)
            print(
                f"[providers] OK lang={lang} provider={best.get('provider')} "
                f"id={best.get('resolved_id')} type={'tv' if is_tv else 'movie'} "
                f"calidad={best.get('height') or '?'} (early-exit, pending={len(pending)})"
            )
            return best
    finally:
        # Gane quien gane (o se agote el tiempo), lo que siga corriendo sobra:
        # el token corta sus sondeos en la siguiente petición de red.
        token.cancel()
        for future in futs:
            future.cancel()
        _save_rank()

    # Sin ganador, los proveedores pendientes no confirman que falte el título.
    chain_cut = bool(pending or queue or mirrors) or any(
        res.get("error") == "cancelled" and time.monotonic() >= deadline
        for res in results.values()
    )
    slow = any(res.get("error") == "provider_budget_timeout" for res in results.values())
    tried = []
    not_started = set(queue + mirrors)
    for name in chain:
        res = results.get(name) or empty_result(
            name, error="not_started" if name in not_started else "provider_timeout",
        )
        tried.append(
            {
                "source": name,
                "id": res.get("resolved_id"),
                "error": res.get("error"),
                "error_class": res.get("error_class") or _classify_error(res.get("error")),
            }
        )
    errors = {trial["error"] for trial in tried}
    classes = {trial["error_class"] for trial in tried}
    unreachable = {PROVIDER_DOWN, PROVIDER_BLOCKED, PROVIDER_BUSY, TOKEN_EXPIRED, "resolve_exception", "cancelled", "not_started"}
    answered = [
        trial for trial in tried
        if trial["error_class"] not in unreachable
        and not str(trial["error_class"]).endswith("circuit_open")
    ]
    most_answered = len(answered) >= 2 and 2 * len(answered) >= len(tried)
    # La cadena terminó entera y solo algún proveedor superó su propio límite:
    # si la mayoría respondió "no lo tengo", el título falta en ese idioma.
    # Antes un solo proveedor lento (cinecalidad buscando 4 variantes) hacía
    # que todo se diera por "tiempo agotado, quedaron servidores sin confirmar".
    if chain_cut or (slow and not most_answered):
        reason = "provider_timeout"
    elif "no_direct_source" in errors:
        reason = "no_direct_source"
    elif errors & {"wrong_file", "validation_failed"}:
        reason = "sources_unplayable"
    elif (classes & {PROVIDER_DOWN, PROVIDER_BLOCKED, PROVIDER_BUSY, "resolve_exception"}
          or errors & {"circuit_open", "resolve_exception", "provider_missing"}):
        # Un proveedor bloqueado (o con el circuito abierto) no debe tapar lo
        # que sí contestaron los demás: si dos o más respondieron "no está en
        # el catálogo" y son mayoría, el título falta en ese idioma. Decir
        # "algunos servidores no respondieron" empuja al usuario a reintentar
        # en vez de a probar otro audio.
        if most_answered:
            reason = "no_stream"
        else:
            reason = "providers_unreachable"
    else:
        reason = "no_stream"
    if reason in ("no_stream", "sources_unplayable") and network_down(
        probe=any(_looks_like_dns(res) for res in results.values())
    ):
        # Corte de red: los "no encontrado" de esta búsqueda no valen.
        reason = "providers_unreachable"
    out = empty_result(chain[0], error=reason)
    out["tried"] = tried
    out["lang"] = lang
    iframes, iframe_provider = collect_iframes(chain, results)
    if iframes:
        # Último recurso: nadie dio stream directo, pero hay reproductor embebible.
        out["iframes"] = iframes
        out["iframe_provider"] = iframe_provider
    out["error_class"] = out.get("error_class") or _classify_error(out.get("error"))
    print(
        f"[providers] FAIL lang={lang} tried="
        + ",".join(f"{x.get('source')}:{x.get('error')}" for x in tried),
        flush=True,
    )
    return out
