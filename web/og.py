"""Portadas Open Graph (1200x630) con Pillow: título, canal de TV y fallback.

Movido desde server.py. Lo que necesita TMDB (`_og_title_image`) sigue en
server.py para que los tests puedan parchear `server.tmdb`.
"""
import io
import re
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
SITE_NAME = "Kinora"

_OG_SIZE = (1200, 630)
_OG_CACHE: dict = {}
_OG_CACHE_LOCK = threading.Lock()
_OG_TTL = 6 * 3600.0
_OG_UA = {"User-Agent": "Mozilla/5.0 (compatible; KinoraOG/1.0)"}


def _og_logo_path():
    """PNG transparente del logo (vite lo deja en dist/assets al compilar)."""
    for candidate in (
        DIST / "assets" / "kinora-logo.png",
        ROOT / "public" / "assets" / "kinora-logo.png",
    ):
        if candidate.exists():
            return candidate
    return None


def _og_download(url: str, timeout: int = 9) -> bytes:
    with urlopen(Request(url, headers=_OG_UA), timeout=timeout) as res:
        return res.read()


def _og_cover(img, size):
    from PIL import Image

    width, height = size
    ratio = max(width / max(1, img.width), height / max(1, img.height))
    resized = img.resize(
        (max(1, int(img.width * ratio + 0.5)), max(1, int(img.height * ratio + 0.5))),
        Image.LANCZOS,
    )
    left = (resized.width - width) // 2
    top = (resized.height - height) // 2
    return resized.crop((left, top, left + width, top + height))


def _og_font(size: int):
    from PIL import ImageFont

    for name in ("DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf", "Arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _og_brand_layer(size):
    """Degradado azul en la esquina + logo Kinora, con transparencia."""
    from PIL import Image

    from PIL import ImageChops

    width, height = size
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    glow_box = (max(2, int(width * 0.48)), max(2, int(height * 0.54)))
    glow = Image.radial_gradient("L").resize(glow_box)
    radial = glow.point(lambda value: max(0, int((1 - value / 255.0) ** 1.8 * 185)))
    # Fundido en los bordes del recuadro: sin esto el degradado terminaba en
    # una línea recta visible sobre la portada.
    fade_x = Image.linear_gradient("L").rotate(90, expand=True).resize(glow_box)
    fade_x = fade_x.point(lambda value: 255 - value)
    fade_y = Image.linear_gradient("L").resize(glow_box).point(lambda value: 255 - value)
    alpha = ImageChops.multiply(ImageChops.multiply(radial, fade_x), fade_y)
    tint = Image.new("RGBA", glow_box, (54, 116, 255, 255))
    tint.putalpha(alpha)
    layer.alpha_composite(tint, (0, 0))

    logo_path = _og_logo_path()
    if logo_path:
        try:
            logo = Image.open(logo_path).convert("RGBA")
            box = max(56, int(height * 0.15))
            logo = logo.resize((box, box), Image.LANCZOS)
            layer.alpha_composite(logo, (int(height * 0.055), int(height * 0.045)))
        except Exception:  # noqa: BLE001
            pass
    return layer


def _og_encode(img) -> bytes:
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def _og_channel_image(channel: dict) -> bytes:
    """Fondo oscuro + logo del canal + nombre, con la marca en la esquina."""
    from PIL import Image, ImageChops, ImageDraw

    width, height = _OG_SIZE
    canvas = Image.new("RGBA", _OG_SIZE, (3, 6, 15, 255))
    draw = ImageDraw.Draw(canvas)
    top_color = (10, 26, 62)
    bottom_color = (1, 3, 10)
    for y in range(height):
        ratio = y / max(1, height - 1)
        draw.line(
            [(0, y), (width, y)],
            fill=tuple(
                int(top_color[i] + (bottom_color[i] - top_color[i]) * ratio) for i in range(3)
            )
            + (255,),
        )
    canvas = Image.alpha_composite(canvas, _og_brand_layer(_OG_SIZE))

    tile = int(height * 0.42)
    center_x, center_y = width // 2, int(height * 0.42)
    radius = tile // 2
    center_box = (center_x - radius, center_y - radius, center_x + radius, center_y + radius)
    name = channel.get("name") or SITE_NAME
    logo_url = str(channel.get("logo") or "")
    brand_logo = "kinora-logo" in logo_url.lower()

    drew_logo = False
    if logo_url:
        try:
            logo = Image.open(io.BytesIO(_og_download(logo_url))).convert("RGBA")
            if brand_logo:
                # La marca de Kinora se muestra libre: sin placa ni recorte.
                side = int(tile * 0.62)
                ratio = min(side / max(1, logo.width), side / max(1, logo.height))
                logo = logo.resize(
                    (max(1, int(logo.width * ratio)), max(1, int(logo.height * ratio))),
                    Image.LANCZOS,
                )
                canvas.alpha_composite(
                    logo, (center_x - logo.width // 2, center_y - logo.height // 2)
                )
            else:
                # Placa circular + recorte: cualquier logo de canal queda con la
                # misma forma, sin esquinas rectas que rompan la tarjeta.
                draw = ImageDraw.Draw(canvas)
                draw.ellipse(center_box, fill=(255, 255, 255, 236))
                side = int(tile * 0.74)
                ratio = min(side / max(1, logo.width), side / max(1, logo.height))
                logo = logo.resize(
                    (max(1, int(logo.width * ratio)), max(1, int(logo.height * ratio))),
                    Image.LANCZOS,
                )
                plate = Image.new("RGBA", (tile, tile), (0, 0, 0, 0))
                plate.alpha_composite(
                    logo, ((tile - logo.width) // 2, (tile - logo.height) // 2)
                )
                circle = Image.new("L", (tile, tile), 0)
                ImageDraw.Draw(circle).ellipse([0, 0, tile - 1, tile - 1], fill=255)
                plate.putalpha(ImageChops.multiply(plate.getchannel("A"), circle))
                canvas.alpha_composite(plate, (center_x - radius, center_y - radius))
            drew_logo = True
        except Exception:  # noqa: BLE001
            drew_logo = False

    draw = ImageDraw.Draw(canvas)
    if not drew_logo:
        draw.ellipse(center_box, fill=(255, 255, 255, 236))
        mono_font = _og_font(int(tile * 0.4))
        words = [piece for piece in re.split(r"[^\w]+", name, flags=re.UNICODE) if piece]
        mono = "".join(word[0] for word in words[:2]).upper()[:2] or "TV"
        try:
            mono_w = draw.textlength(mono, font=mono_font)
        except Exception:  # noqa: BLE001
            mono_w = 0
        draw.text(
            (center_x - mono_w / 2, center_y - tile * 0.24),
            mono,
            font=mono_font,
            fill=(24, 62, 160, 255),
        )

    name_font = _og_font(58)
    try:
        name_width = draw.textlength(name, font=name_font)
    except Exception:  # noqa: BLE001
        name_width = 0
    draw.text(
        (center_x - name_width / 2, center_y + tile // 2 + 40),
        name,
        font=name_font,
        fill=(244, 248, 255, 255),
    )

    sub_font = _og_font(26)
    subtitle = f"{channel.get('category') or 'TV'} · {SITE_NAME} en vivo"
    try:
        sub_width = draw.textlength(subtitle, font=sub_font)
    except Exception:  # noqa: BLE001
        sub_width = 0
    draw.text(
        (center_x - sub_width / 2, center_y + tile // 2 + 114),
        subtitle,
        font=sub_font,
        fill=(160, 196, 255, 255),
    )
    return _og_encode(canvas)


def _og_fallback_png() -> bytes:
    """Imagen de marca para cuando TMDB/el logo fallan (nunca un 500 vacío)."""
    from PIL import Image, ImageDraw

    with _OG_CACHE_LOCK:
        hit = _OG_CACHE.get("fallback")
    if hit:
        return hit[1]
    width, height = _OG_SIZE
    canvas = Image.new("RGBA", _OG_SIZE, (3, 6, 15, 255))
    canvas = Image.alpha_composite(canvas, _og_brand_layer(_OG_SIZE))
    draw = ImageDraw.Draw(canvas)
    font = _og_font(74)
    try:
        text_width = draw.textlength(SITE_NAME, font=font)
    except Exception:  # noqa: BLE001
        text_width = 0
    draw.text(((width - text_width) / 2, height / 2 - 44), SITE_NAME, font=font, fill=(244, 248, 255, 255))
    png = _og_encode(canvas)
    with _OG_CACHE_LOCK:
        _OG_CACHE["fallback"] = (time.time(), png)
    return png
