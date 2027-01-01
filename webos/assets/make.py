#!/usr/bin/env python3
"""Regenera los iconos y la pantalla de arranque desde el logo del repositorio. Necesita Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
icon = Image.open(ROOT / "tv/app/src/main/res/mipmap-xhdpi/icono.png").convert("RGBA")
logo = Image.open(ROOT / "public/assets/kinora-logo.png").convert("RGBA")

for name, size in (("icon.png", 80), ("largeIcon.png", 130)):
    icon.resize((size, size), Image.LANCZOS).save(HERE / name, optimize=True)

splash = Image.new("RGB", (1920, 1080), "#030818")
glow = Image.new("L", splash.size, 0)
ImageDraw.Draw(glow).ellipse((560, 140, 1360, 940), fill=110)
splash.paste("#0f2a66", mask=glow.filter(ImageFilter.GaussianBlur(170)))
logo = logo.resize((300, 300), Image.LANCZOS)
splash.paste(logo, (810, 390), logo)
splash.save(HERE / "splash.png", optimize=True)
