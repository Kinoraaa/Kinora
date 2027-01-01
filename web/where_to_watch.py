"""«Dónde verla»: en qué servicios con licencia está un título, por país (datos de JustWatch vía TMDB)."""
from __future__ import annotations

from urllib.parse import quote

LOGO = "https://image.tmdb.org/t/p/w154"
GROUPS = (("suscripcion", ("flatrate",)), ("gratis", ("free", "ads")), ("alquiler", ("rent", "buy")))
# TMDB solo da su propia página: en los servicios conocidos se abre directamente la búsqueda del título.
SEARCH = {
    8: "https://www.netflix.com/search?q={}", 119: "https://www.primevideo.com/search?phrase={}", 9: "https://www.primevideo.com/search?phrase={}",
    3: "https://play.google.com/store/search?c=movies&q={}", 2: "https://tv.apple.com/search?term={}", 350: "https://tv.apple.com/search?term={}",
    192: "https://www.youtube.com/results?search_query={}", 188: "https://www.youtube.com/results?search_query={}",
    283: "https://www.crunchyroll.com/es/search?q={}", 11: "https://mubi.com/es/search/films?query={}",
}


def where_to_watch(tmdb, media: str, title_id: int, country: str, title: str = "") -> dict:
    """`tmdb(ruta, **parametros)` es la función del servidor, con su clave y su caché. Trae también el reparto."""
    base = "tv" if media == "tv" else "movie"
    # Una sola consulta para todos los países: la caché del servidor sirve a cualquiera.
    data = tmdb(f"{base}/{title_id}", append_to_response="watch/providers,credits", language="es-MX")
    here = ((data.get("watch/providers") or {}).get("results") or {}).get(country) or {}
    link = here.get("link") or f"https://www.themoviedb.org/{base}/{title_id}/watch"
    groups = []
    for key, kinds in GROUPS:
        seen, services = set(), []
        for row in sorted((r for kind in kinds for r in here.get(kind) or []), key=lambda r: r.get("display_priority") or 0):
            number, name = row.get("provider_id"), row.get("provider_name")
            if not name or number in seen:
                continue
            seen.add(number)
            search = SEARCH.get(number)
            services.append({
                "id": number, "name": name, "logo": LOGO + row["logo_path"] if row.get("logo_path") else "",
                "url": search.format(quote(title)) if search and title else link,
            })
        if services:
            groups.append({"key": key, "services": services})
    cast = [{"name": row["name"], "role": row.get("character") or "", "photo": LOGO.replace("w154", "w185") + row["profile_path"] if row.get("profile_path") else ""}
            for row in ((data.get("credits") or {}).get("cast") or [])[:12] if row.get("name")]
    return {"country": country, "link": link, "groups": groups, "cast": cast}
