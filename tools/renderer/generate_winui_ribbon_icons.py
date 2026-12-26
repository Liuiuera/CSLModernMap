from __future__ import annotations

import sys
from pathlib import Path
import json
import re

from PIL import Image, ImageDraw, ImageFont

RENDER_ROOT = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer"
sys.path.insert(0, str(RENDER_ROOT))

from csmodernmap.ui_palette import DARK, LIGHT


def generate() -> int:
    fonts = RENDER_ROOT / "resources/fonts"
    font = ImageFont.truetype(str(fonts / "tabler-icons.ttf"), 104)
    codepoints = {name: int(value, 16) for name, value in re.findall(
        r'.ti-([\w-]+):before\s*\{[^}]*content:\s*[\"\']\\([0-9a-fA-F]+)',
        (fonts / "tabler-icons.css").read_text(encoding="utf-8"))}
    assets = RENDER_ROOT / "winui" / "Assets"
    definitions = json.loads((assets / "ribbon-icons.json").read_text(encoding="utf-8"))
    count = 0
    variants = [(name, domain, theme, getattr(tokens, domain), getattr(tokens, domain + "_TILE"))
                for name, domain in sorted({tuple(value) for value in definitions.values()})
                for theme, tokens in (("light", LIGHT), ("dark", DARK))]
    variants += [(name, "", "mono", "#FFFFFF", None)
                 for name in sorted({value[0] for value in definitions.values()})]
    for name, domain, theme, color, tile in variants:
        if name not in codepoints:
            raise ValueError(f"Missing Tabler glyph: {name}")
        image = Image.new("RGBA", (128, 128))
        draw = ImageDraw.Draw(image)
        if tile:
            draw.rounded_rectangle((0, 0, 127, 127), 28, fill=tile)
        glyph = chr(codepoints[name])
        left, top, right, bottom = font.getbbox(glyph)
        draw.text(((128-left-right)/2, (128-top-bottom)/2), glyph, font=font, fill=color)
        folder = assets / "Ribbon" / theme
        folder.mkdir(parents=True, exist_ok=True)
        filename = f"{domain}-{name}.png" if domain else f"{name}.png"
        image.save(folder / filename)
        count += 1
    print(f"Generated {count} Ribbon icons at 128 px")
    return count


if __name__ == "__main__":
    generate()
