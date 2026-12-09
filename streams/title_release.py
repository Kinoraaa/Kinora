"""Fecha del primer estreno público registrado para una ficha."""

from datetime import date

# TMDB: cine limitado, cine general, digital, físico y TV.
_PUBLIC_RELEASE_TYPES = {2, 3, 4, 5, 6}


def _date_only(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def public_release_date(data, media):
    if media == "tv":
        return _date_only(data.get("first_air_date"))

    public_dates = []
    premiere_dates = set()
    for country in (data.get("release_dates") or {}).get("results") or []:
        for release in country.get("release_dates") or []:
            day = _date_only(release.get("release_date"))
            if day is None:
                continue
            release_type = release.get("type")
            if release_type in _PUBLIC_RELEASE_TYPES:
                public_dates.append(day)
            elif release_type == 1:
                premiere_dates.add(day)

    if public_dates:
        return min(public_dates)
    primary = _date_only(data.get("release_date"))
    return primary if primary not in premiere_dates else None
