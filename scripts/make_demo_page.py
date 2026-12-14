#!/usr/bin/env python3
"""Generate the synthetic archive page used by the web UI demo mode.

The image is entirely fictional: names, numbers and layout are invented so the
demo never ships a real archival scan. Re-run to regenerate:

    python3 scripts/make_demo_page.py review-ui/public/demo-archive-page.jpg
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/urw-base35/Z003-MediumItalic.otf",
    "/usr/share/fonts/truetype/freefont/FreeSerifItalic.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
]

ROWS = [
    ("1", "Сентября 20", "Анна", "с. Никольское крестьянинъ Петръ Ивановъ Орловъ", "Іоаннъ Петровъ Орловъ"),
    ("2", "Сентября 22", "Михаилъ", "той же деревни крестьянинъ Сергѣй Андреевъ Ковалёвъ", "Николай Степановъ"),
    ("3", "Сентября 24", "Марія", "дер. Сосновки крестьянинъ Ѳедоръ Павловъ Березинъ", "Василій Ивановъ"),
    ("4", "Сентября 27", "Ѳеодоръ", "с. Никольское отставной рядовой Андрей Устиновъ", "Григорій Антоновъ"),
    ("5", "Октября 1", "Евдокія", "дер. Горки крестьянинъ Илья Романовъ Журавлёвъ", "Петръ Орловъ"),
    ("6", "Октября 3", "Алексѣй", "с. Никольское мѣщанинъ Яковъ Антоновъ", "Димитрій Ковалёвъ"),
    ("7", "Октября 6", "Параскева", "дер. Сосновки крестьянинъ Тимоѳей Березинъ", "Ѳома Устиновъ"),
]


def font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def main(output: Path) -> None:
    rng = random.Random(1861)
    width, height = 2400, 1700
    page = Image.new("RGB", (width, height), (226, 214, 188))
    pixels = page.load()
    for _ in range(90_000):
        x, y = rng.randrange(width), rng.randrange(height)
        shade = rng.randint(-22, 10)
        r, g, b = pixels[x, y]
        pixels[x, y] = (r + shade, g + shade, b + shade)
    page = page.filter(ImageFilter.GaussianBlur(1.2))
    draw = ImageDraw.Draw(page)
    ink = (52, 40, 30)
    title = font(64)
    body = font(40)
    draw.text((120, 70), "Часть первая. О родившихся", font=title, fill=ink)
    columns = [120, 230, 520, 800, 1900, 2300]
    top, row_height = 190, 180
    for x in columns:
        draw.line([(x, top), (x, top + row_height * (len(ROWS) + 1))], fill=ink, width=3)
    for index in range(len(ROWS) + 2):
        y = top + index * row_height
        draw.line([(columns[0], y), (columns[-1], y)], fill=ink, width=3)
    headers = ["№", "Мѣсяцъ и день", "Имя родившагося", "Званіе, имя и вѣроисповѣданіе родителей", "Воспріемники"]
    for x, label in zip(columns, headers):
        draw.text((x + 14, top + 60), label, font=font(30), fill=ink)
    for row_index, row in enumerate(ROWS, start=1):
        y = top + row_index * row_height + 50
        for x, value in zip(columns, row):
            jitter = rng.randint(-6, 6)
            draw.text((x + 18, y + jitter), value, font=body, fill=ink)
    draw.text((1720, 90), "ДЕМО · вымышленный документ", font=font(32), fill=(140, 40, 30))
    page = page.convert("L").convert("RGB")
    output.parent.mkdir(parents=True, exist_ok=True)
    page.save(output, quality=85)


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "review-ui/public/demo-archive-page.jpg"))
