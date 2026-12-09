"""Interpretación de búsquedas del catálogo. No interviene en los proveedores."""

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
import re
import unicodedata


# Tipo de contenido, estrenos y géneros comunes en los idiomas de la interfaz.
_FIELDS = ("movie", "tv", "recent", 16, "anime", 27, 35, 28, 99)
_TERMS = {
    "es": (
        "pelicula peliculas cine", "serie series temporada temporadas", "reciente recientes nuevo nuevos nueva nuevas estreno estrenos|recien estrenadas|recien estrenados",
        "animacion animada animadas animado animados", "anime animes", "terror horror", "comedia comedias", "accion", "documental documentales",
    ),
    "en": (
        "movie movies film films cinema", "series show shows|tv|tv show|tv shows", "recent latest new|new releases|recent releases",
        "animation animated cartoon cartoons", "anime", "horror", "comedy comedies", "action", "documentary documentaries",
    ),
    "pt": (
        "filme filmes cinema", "serie series", "recente recentes novo novos nova novas lancamento lancamentos|recem lancados|recem lancadas",
        "animacao animacoes animado animados animada animadas|desenho animado|desenhos animados", "anime animes", "terror horror", "comedia comedias", "acao", "documentario documentarios",
    ),
    "fr": (
        "film films cinema", "serie series", "recent recents recente recentes nouveau nouveaux nouvelle nouvelles|sorties recentes",
        "animation animee animees dessins|dessin anime|dessins animes", "anime animes", "horreur", "comedie comedies", "action", "documentaire documentaires",
    ),
    "de": (
        "film filme", "serie serien|tv serien", "neu neue neueste neuesten aktuell aktuelle",
        "animation animationsfilm animationsfilme zeichentrick zeichentrickfilm zeichentrickfilme", "anime animes", "horror horrorfilm horrorfilme",
        "komodie komodien", "action actionfilm actionfilme", "dokumentation dokumentationen dokumentarfilm dokumentarfilme",
    ),
    "it": (
        "film cinema", "serie|serie tv", "recente recenti nuovo nuovi nuova nuove|ultime uscite",
        "animazione animato animati|cartoni animati", "anime", "horror orrore", "commedia commedie", "azione", "documentario documentari",
    ),
    "ru": (
        "фильм фильмы кино", "сериал сериалы", "новые новый новинки свежие недавние последние",
        "анимация анимационные мультфильм мультфильмы", "аниме", "ужасы", "комедия комедии комедийные",
        "боевик боевики", "документальные документалистика",
    ),
    "ja": (
        "映画", "ドラマ シリーズ テレビ番組", "最近 最新 新作 新着 新しい",
        "アニメーション", "アニメ", "ホラー", "コメディ", "アクション", "ドキュメンタリー",
    ),
    "ko": (
        "영화", "드라마 시리즈|tv 프로그램", "최근 최신 신작|새로운",
        "애니메이션 만화", "일본애니|일본 애니", "공포 호러", "코미디", "액션", "다큐멘터리",
    ),
    "zh": (
        "电影 電影 影片", "电视剧 電視劇 剧集 劇集 影集", "最近 最新 近期 新片 新上映 新上架 最近上映 近期上映",
        "动画 動畫 动漫 動漫 卡通", "日漫 日本动画 日本動畫", "恐怖", "喜剧 喜劇", "动作 動作", "纪录片 紀錄片",
    ),
    "ar": (
        "فيلم افلام أفلام", "مسلسل مسلسلات", "حديث حديثة جديد جديدة احدث أحدث|صدرت مؤخرا|صدرت مؤخرًا",
        "انيميشن أنيميشن كرتون|رسوم متحركة|الرسوم المتحركة", "انمي أنمي", "رعب", "كوميديا كوميدية", "اكشن أكشن حركة", "وثائقي وثائقية",
    ),
    "hi": (
        "फ़िल्म फ़िल्में फिल्म फिल्में मूवी", "सीरीज़ सीरीज धारावाहिक|टीवी शो", "नई नए नया नवीनतम हालिया",
        "एनीमेशन एनिमेशन एनिमेटेड कार्टून", "एनीमे", "हॉरर डरावनी", "कॉमेडी हास्य", "एक्शन", "डॉक्यूमेंट्री वृत्तचित्र",
    ),
    "tr": (
        "film filmler filmi filmleri", "dizi diziler dizisi dizileri", "yeni son güncel",
        "animasyon|çizgi film|çizgi filmler", "anime", "korku", "komedi", "aksiyon", "belgesel belgeseller",
    ),
    "id": (
        "film bioskop", "seri serial|acara tv", "baru terbaru terkini",
        "animasi kartun", "anime", "horor", "komedi", "aksi laga", "dokumenter",
    ),
    "vi": (
        "phim|phim lẻ|điện ảnh", "|phim bộ|phim truyền hình|chương trình truyền hình", "mới|mới nhất|gần đây|mới ra mắt",
        "hoạt hình", "anime", "kinh dị", "hài|hài hước", "hành động", "tài liệu",
    ),
}

_CONNECTORS = {
    "es": "de del la las el los una un y o para sobre ver dame recomienda recomiendame",
    "en": "a an the of and for about find me recommend some watch|show me",
    "pt": "de do da dos das e para um uma ver",
    "fr": "de du des d le la les l un une et pour à voir",
    "de": "der die das und für von zum anschauen",
    "it": "di del della dei delle e per da vedere",
    "ru": "и про для смотреть",
    "ja": "の な を と おすすめ",
    "ko": "의 및 추천",
    "zh": "的 和 推荐 推薦",
    "ar": "و عن من",
    "hi": "की के का और लिए दिखाओ",
    "tr": "ve için",
    "id": "dan yang untuk rekomendasi",
    "vi": "và về|cho tôi|gợi ý",
}

_LATIN_VARIANTS = str.maketrans({"đ": "d", "ı": "i"})
_COMPACT_LOCALES = {"ja", "zh", "ko"}

_DISCOVERY_MODIFIERS = {
    "es": ("|este año|de este año", "mejor mejores|mejor valoradas|mejor calificadas"),
    "en": ("|this year", "best|top rated|highest rated"),
    "pt": ("|este ano|deste ano", "melhor melhores|mais bem avaliados"),
    "fr": ("|cette année|de cette année", "meilleur meilleurs meilleure meilleures|les mieux notés"),
}

_EXTRA_GENRES = {
    12: "aventura aventuras adventure",
    14: "fantasia fantasy",
    18: "drama dramas",
    36: "historia historica historicas history historical",
    37: "western",
    53: "suspense suspenso suspensa thriller thrillers",
    80: "crimen crime",
    878: "cienciaficcion scifi|ciencia ficcion|science fiction|sci fi",
    9648: "misterio mystery",
    10402: "musical musica music",
    10749: "romance romances amor romantica romanticas romantico romanticos romantic love",
    10751: "familia familiar familiares family",
    10752: "guerra war",
    10762: "infantil infantiles ninos ninas kids children|para niños",
}

_THEMES = {
    "es": "navidad navidena navidenas navideno navidenos",
    "en": "christmas xmas",
    "pt": "natal natalino natalina natalinos natalinas",
    "fr": "noel",
    "de": "weihnachten weihnachtsfilm weihnachtsfilme",
    "it": "natale natalizio natalizie natalizi",
    "ru": "рождество рождественские",
    "ja": "クリスマス",
    "ko": "크리스마스",
    "zh": "圣诞 聖誕 圣诞节 聖誕節",
    "ar": "|عيد الميلاد|أفلام عيد الميلاد",
    "hi": "क्रिसमस",
    "tr": "noel",
    "id": "natal",
    "vi": "|giáng sinh",
}

_GENRE_ALIASES = {
    "pt": ("romance romântico românticos românticas amor", "aventura aventuras"),
    "fr": ("romance romantique romantiques amour", "aventure aventures"),
    "de": ("romantik liebesfilm liebesfilme liebe", "abenteuer abenteuerfilm abenteuerfilme"),
    "it": ("romantico romantici romantiche amore", "avventura avventure"),
    "ru": ("мелодрама мелодрамы романтика любовь", "приключения приключенческие"),
    "ja": ("恋愛 ロマンス", "冒険 アドベンチャー"),
    "ko": ("로맨스 사랑", "모험 어드벤처"),
    "zh": ("爱情 愛情 浪漫", "冒险 冒險"),
    "ar": ("رومانسي رومانسية حب", "مغامرة مغامرات"),
    "hi": ("रोमांस रोमांटिक प्यार प्रेम", "साहसिक"),
    "tr": ("romantik aşk", "macera"),
    "id": ("romantis romansa cinta", "petualangan"),
    "vi": ("|tình cảm|lãng mạn|tình yêu", "|phiêu lưu"),
}


def normalize(value: str) -> str:
    # Quita tildes latinas; conserva las marcas que forman letras en otros alfabetos.
    value = unicodedata.normalize("NFKD", value.casefold().translate(_LATIN_VARIANTS))
    result = []
    latin = False
    for character in value:
        category = unicodedata.category(character)[0]
        if category == "M":
            if not latin:
                result.append(character)
        elif category in "LN":
            result.append(str(unicodedata.decimal(character)) if character.isdecimal() else character)
            latin = unicodedata.name(character, "").startswith("LATIN")
        else:
            result.append(" ")
            latin = False
    return " ".join(unicodedata.normalize("NFC", "".join(result)).split())


def one_edit(left: str, right: str) -> bool:
    """Una inserción, omisión, sustitución o transposición de vecinos."""
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        differences = [i for i, (a, b) in enumerate(zip(left, right)) if a != b]
        if len(differences) < 2:
            return True
        if len(differences) == 2:
            first, second = differences
            return second == first + 1 and left[first:second + 1] == right[first:second + 1][::-1]
        return False
    if len(left) > len(right):
        left, right = right, left
    index = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), len(left))
    return left[index:] == right[index + 1:]


def _aliases(spec):
    if "|" in spec:
        first, *phrases = spec.split("|")
        return (*first.split(), *(phrase.strip() for phrase in phrases))
    return spec.split()


@lru_cache(maxsize=len(_TERMS))
def _vocabulary(locale):
    words = {}
    for role, spec in zip(_FIELDS, _TERMS[locale]):
        words.update((normalize(alias), role) for alias in _aliases(spec))
    if locale in ("es", "en"):
        for genre, spec in _EXTRA_GENRES.items():
            words.update((normalize(alias), genre) for alias in _aliases(spec))
    for genre, spec in zip((10749, 12), _GENRE_ALIASES.get(locale, ())):
        words.update((normalize(alias), genre) for alias in _aliases(spec))
    for role, spec in zip(("this_year", "top_rated"), _DISCOVERY_MODIFIERS.get(locale, ())):
        words.update((normalize(alias), role) for alias in _aliases(spec) if alias)
    if locale == "es":
        words.update(dict.fromkeys(("dibujo", "dibujos", "munequito", "munequitos"), 16))
        words.update(dict.fromkeys(("muneco", "munecos"), "colloquial_animation"))
    words.update((normalize(alias), "christmas") for alias in _aliases(_THEMES.get(locale, "")))
    for alias in _aliases(_CONNECTORS[locale]):
        words.setdefault(normalize(alias), None)
    if locale in _COMPACT_LOCALES:
        words = {alias.replace(" ", ""): role for alias, role in words.items()}
    return words, sorted(words, key=len, reverse=True)


@dataclass(frozen=True)
class Intent:
    media: str | None
    genres: tuple[int, ...]
    recent: bool
    anime: bool
    christmas: bool = False
    this_year: bool = False
    top_rated: bool = False


def parse_intent(query: str, locale: str) -> Intent | None:
    words, phrases = _vocabulary(locale if locale in _TERMS else "en")
    text = normalize(query)
    compact = locale in _COMPACT_LOCALES
    if compact:
        text = text.replace(" ", "")
    roles = set()
    repaired = False
    while text:
        alias = next((phrase for phrase in phrases if text.startswith(phrase) and (
            compact or len(text) == len(phrase) or text[len(phrase)] == " "
        )), None)
        if alias is None:
            token = text.split(" ", 1)[0]
            if len(token) < 4 or compact:
                return None
            near = {role for word, role in words.items() if role is not None and len(word) >= 4 and one_edit(token, word)}
            if len(near) != 1:
                return None
            roles.update(near)
            repaired = True
            text = text[len(token):].lstrip()
            continue
        role = words[alias]
        roles.add(role)
        if locale == "de" and isinstance(role, int) and alias.endswith(("film", "filme")):
            roles.add("movie")
        text = text[len(alias):].lstrip()

    genres = {role for role in roles if isinstance(role, int)}
    anime = "anime" in roles
    recent = "recent" in roles
    christmas = "christmas" in roles
    this_year = "this_year" in roles
    top_rated = "top_rated" in roles
    media_roles = roles & {"movie", "tv"}
    media = next(iter(media_roles)) if len(media_roles) == 1 else None
    if anime:
        genres.add(16)
    if "colloquial_animation" in roles:
        if not media or not (this_year or top_rated or recent):
            return None
        genres.add(16)
    if not (genres or recent or christmas or (media and (this_year or top_rated))):
        return None
    if repaired and not (media or recent or (christmas and genres)):
        return None
    return Intent(media, tuple(sorted(genres)), recent, anime, christmas, this_year, top_rated)


_KEY_POSITIONS = {
    key: (index * 4 + stagger, row)
    for row, (stagger, keys) in enumerate(((0, "qwertyuiop"), (1, "asdfghjklñ"), (3, "zxcvbnm")))
    for index, key in enumerate(keys)
}
_SILENT_H = re.compile(r"(?<![cs])h")
_SOFT_C = re.compile(r"c(?=[ei])")
_SIBILANT_S = re.compile(r"s(?=([aeiou]))")
_SWAP_BV = str.maketrans("bv", "vb")
_SPANISH_SOUNDS = str.maketrans("vz", "bs")
_NUMBERS = re.compile(r"\d+")


def _substitution_cost(left, right):
    if left == right:
        return 0
    a, b = _KEY_POSITIONS.get(left), _KEY_POSITIONS.get(right)
    return 3 if a and b and abs(a[1] - b[1]) <= 1 and abs(a[0] - b[0]) <= 4 else 4


def _edit_score(left, right, *, steps=None):
    """Distancia de edición con transposiciones y menor costo para teclas vecinas."""
    length = min(len(left), len(right))
    if steps is None:
        steps = 2 if length >= 7 else 1
    # En títulos cortos solo se admiten transposiciones y teclas adyacentes.
    limit = 3 if length == 4 else steps * 4
    if length < 4 or abs(len(left) - len(right)) > steps:
        return None
    if _NUMBERS.findall(left) != _NUMBERS.findall(right):
        return None

    unreachable = limit + 1
    previous = {column: column * 4 for column in range(min(steps, len(right)) + 1)}
    before_previous = {}
    for row, a in enumerate(left, start=1):
        current = {0: row * 4} if row <= steps else {}
        for column in range(max(1, row - steps), min(len(right), row + steps) + 1):
            b = right[column - 1]
            score = min(
                previous.get(column, unreachable) + 4,
                current.get(column - 1, unreachable) + 4,
                previous.get(column - 1, unreachable) + _substitution_cost(a, b),
            )
            if row > 1 and column > 1 and a == right[column - 2] and b == left[row - 2]:
                score = min(score, before_previous.get(column - 2, unreachable) + 3)
            current[column] = score
        before_previous, previous = previous, current
    score = previous.get(len(right), unreachable)
    return score if score <= limit else None


def _spanish_sound(text):
    if not re.fullmatch(r"[a-z ]+", text):
        return ""
    return _SOFT_C.sub("s", _SILENT_H.sub("", text)).translate(_SPANISH_SOUNDS)


def title_year(query):
    title, _, tail = query.rpartition(" ")
    if title and re.fullmatch(r"[0-9]{4}", tail) and 1870 <= int(tail) <= date.today().year + 1:
        return title, int(tail)
    return query, None


_BORROWED_DIGRAPH = re.compile(r"\b(?:ch|sh)(?=[a-z]{4,})")
_HONORIFICS = ("mr", "ms", "dr", "sr")


@lru_cache(maxsize=len(_TERMS))
def _title_connectors(locale):
    return {normalize(word) for lang in (locale, "en") for word in _aliases(_CONNECTORS.get(lang, ""))}


def _title_words(text, locale):
    words = text.split()
    connectors = _title_connectors(locale)
    return [word for word in words if word not in connectors] or words


def _borrowed(word):
    return _BORROWED_DIGRAPH.sub("sh", word)


def _word_score(word, target, locale):
    if word == target:
        return 0
    if word.isdecimal() or target.isdecimal():
        return None
    if len(word) >= 3 and min(len(word), len(target)) * 2 >= max(len(word), len(target)):
        if target.startswith(word) or (min(len(word), len(target)) >= 5 and
                                       (word.endswith(target) or target.endswith(word))):
            return 2 + abs(len(word) - len(target))
        sound = _spanish_sound(word) if locale == "es" else ""
        if sound and sound == _spanish_sound(target):
            return 3
        left, right = _borrowed(word), _borrowed(target)
        edit = _edit_score(left, right, steps=2 if len(word) >= 5 else 1)
        if edit is not None:
            if min(len(left), len(right)) >= 6 and left[:5] == right[:5]:
                return min(6, 3 + edit)
            return 3 + edit
        if word[0] == target[0] and len(target) > len(word):
            letters = iter(target)
            if all(letter in letters for letter in word):
                return 9
    if word in _HONORIFICS and target in _HONORIFICS and one_edit(word, target):
        return 7
    if min(len(word), len(target)) >= 5 and word[0] == target[0]:
        a, b = set(word), set(target)
        if len(a & b) >= max(4, (2 * len(a | b) + 2) // 3):
            return 12
    return None


def _partial_title_score(query, title, locale):
    words = _title_words(query, locale)
    candidates = _title_words(title, locale)
    if len(words) < 2 or len(words) > 12:
        return None
    # Alinea las palabras en orden y permite una omisión cuando quedan dos
    # palabras que identifican el título. Los emparejamientos débiles necesitan
    # al menos un ancla literal (o dos coincidencias cercanas en títulos cortos).
    matches = 0
    exact = 0
    cost = 0
    start = 0
    for word in words:
        choices = [(score, index) for index in range(start, len(candidates))
                   if (score := _word_score(word, candidates[index], locale)) is not None]
        if not choices:
            continue
        score, index = min(choices)
        start = index + 1
        matches += 1
        exact += score == 0
        cost += score
    if matches < 2 or len(words) - matches > 1 or (not exact and cost > 16):
        return None
    if len(words) != matches and (exact < 2 or len(candidates) - matches > 2):
        return None
    return 14 + cost + 7 * (len(words) - matches) + min(4, len(candidates) - matches)


def title_score(query, row, locale="", *, phonetic_only=False):
    """Ordena títulos localizados y originales por coincidencia con la búsqueda."""
    literal = query.replace(" ", "")
    query, year = title_year(query) if locale else (query, None)
    query_words = query.split()
    compact = "".join(query_words)
    sound = _spanish_sound(query) if locale == "es" and len(compact) >= 5 else ""
    best = None
    titles = {normalize(row[key]) for key in ("title", "name", "original_title", "original_name") if row.get(key)}
    if not phonetic_only and any(title.replace(" ", "") == literal for title in titles):
        return 0
    if year and not (row.get("release_date") or row.get("first_air_date") or "").startswith(str(year)):
        return None
    numbers = _NUMBERS.findall(query)
    for title in titles:
        if numbers and numbers != _NUMBERS.findall(title):
            if not phonetic_only and locale and numbers == ["1"] and re.sub(r"\s*1$", "", query).replace(" ", "") == title.replace(" ", ""):
                best = 2 if best is None else min(best, 2)
            continue
        if not phonetic_only and title.replace(" ", "") == compact:
            return 0
        if not phonetic_only and title.startswith(query + " "):
            best = 1
        if best == 1:
            continue
        prefix = " ".join(title.split()[:len(query_words)])
        candidates = (title, prefix) if prefix != title else (title,)
        for index, candidate in enumerate(candidates):
            text = candidate.replace(" ", "")
            score = 12 + index if sound and sound == _spanish_sound(candidate) else None
            if locale and not phonetic_only:
                distance = _edit_score(compact, text)
                if distance is None and _borrowed(compact) != compact:
                    distance = _edit_score(_borrowed(compact), _borrowed(text))
                if distance is not None:
                    score = 2 + distance + index
            elif not locale:
                score = 2 if len(compact) >= 5 and one_edit(compact, text) else None
            if score is not None:
                best = score if best is None else min(best, score)
        if locale and not phonetic_only:
            score = _partial_title_score(query, title, locale)
            if score is not None:
                best = score if best is None else min(best, score)
    return best


def title_probes(query, locale="", *, raw=""):
    """Busca variantes y fragmentos generales, sin reemplazos por título."""
    body, year = title_year(query) if locale else (query, None)
    query = body
    words = sorted((word for word in query.split() if len(word) >= 3), key=len, reverse=True)
    if len(words) > 1:
        first, second = words[:2]
        probes = (first, second if len(second) >= 4 else first[:max(3, min(5, len(first) - 1))])
    elif words and len(words[0]) >= 5:
        word = words[0]
        probes = (word[:max(3, len(word) - 3)], word[1:] if len(word) <= 7 else word[:4])
    elif words and len(words[0]) == 4 and locale:
        probes = (words[0][:-1],)
    else:
        probes = ()
    rewrites = []
    priority = []
    if locale and raw and re.search(r"(?<=\w)/(?=\w)", raw):
        fused = normalize(re.sub(r"(?<=\w)/(?=\w)", "", raw))
        rewrites.append(title_year(fused)[0])
    if locale and re.fullmatch(r"[a-z]{4,} ?1", query):
        priority.append((query[:-1].strip(), "first_part"))
    if locale and re.fullmatch(r"[a-z]+", query):
        if len(query) == 4:
            rewrites.append(query[:2] + query[2:][::-1])
        if len(query) >= 5 and re.match(r"w[aeiou]", query):
            rewrites.append("wh" + query[1:])
        if locale in ("es", "en"):
            rewrites.append(re.sub(r"ai(?=s$)", "ay", query))
            rewrites.append(re.sub(r"m(?=[gk])", "n", query))
        if locale == "es":
            if year and re.search(r"[lrnd]es$", query):
                rewrites.append(query[:-2])
        rewrites.append(re.sub(r"([a-z])\1+", r"\1", query))

    if locale and words and _BORROWED_DIGRAPH.match(query):
        first = query.split()[0]
        other = ("s" if first.startswith("ch") else "c") + first[1:]
        if first.startswith("sh"):
            priority.append((first[:-1], "fragment"))
        if " " not in query:
            priority.append((other, "rewrite"))
        priority.append((other[:-1], "fragment"))
    if locale and re.fullmatch(r"[a-z ]+", query):
        tokens = query.split()
        if len(tokens) >= 2 and tokens[0] in _HONORIFICS:
            for alt in _HONORIFICS:
                if alt != tokens[0] and one_edit(tokens[0], alt):
                    priority.append((" ".join((alt, *tokens[1:])), "fragment"))
        if len(tokens) >= 3:
            for index, token in enumerate(tokens):
                if len(token) == 4 and token[-2] != token[-1]:
                    priority.append((" ".join((*tokens[:index], token[:-2] + token[-2:][::-1],
                                               *tokens[index + 1:])), "fragment"))
                    break
            anchors = _title_words(query, locale)
            if len(anchors) >= 2 and len(anchors[1]) >= 5:
                priority.append((f"{anchors[0]} {anchors[1][:-1]}", "fragment"))

    sounds = ()
    if locale == "es" and len(query.replace(" ", "")) >= 5 and _spanish_sound(query):
        plain = _SILENT_H.sub("", query)
        swap = plain.translate(_SWAP_BV)
        soft = _SOFT_C.sub("s", plain).replace("z", "s")
        if soft == plain:
            soft = _SIBILANT_S.sub(lambda match: "c" if match[1] in "ei" else "z", plain)
        # Solo reservar un sondeo fonético, salvo cuando también se corrigió la h.
        sounds = (swap, plain) if plain != query else (swap if swap != query else soft,)
    candidates = {}
    proposals = [(text, "rewrite") for text in rewrites] + priority
    phonetic = [(text, "sound") for text in sounds]
    single_word = len(_title_words(query, locale)) <= 1
    if single_word:
        proposals.extend(phonetic)
    if year:
        proposals.append((query, "literal"))
    proposals.extend((text, "fragment") for text in probes[:1])
    if locale and not year and re.fullmatch(r"[a-z]{8,}", query):
        proposals.append((query[:4], "collection"))
    proposals.extend((text, "fragment") for text in probes[1:])
    if not single_word:
        proposals.extend(phonetic)
    for text, method in proposals:
        if text and (text != query or method == "literal"):
            candidates.setdefault(text, method)
    return tuple(candidates.items())
