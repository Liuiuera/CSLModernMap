"""更新内置图稿后运行此脚本，生成预览和离线网页共用的完整图集。"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "assets" / "cn_icons"
sys.path[:0] = [str(ROOT / "dev" / "CSLModernMapRenderer"), str(LIBRARY)]
from csmodernmap.poi_color import dominant_icon_rgb
from poi_icon_utils import POIIconMap


def build(appearance):
    icons = POIIconMap(LIBRARY / "icons_map.json", appearance=appearance)
    files = sorted(info["file"] for info in icons.icons)
    side, columns = 48, 16
    atlas = Image.new("RGBA", (columns * side, ((len(files) + columns - 1) // columns) * side))
    index = {}
    for n, key in enumerate(files):
        icon = icons.render_icon(key).convert("RGBA")
        rgb = dominant_icon_rgb(icon)
        color = dominant_icon_rgb(icons.crop_icon(key)) if icons.get_icon(key).get("normalize_content") else rgb
        if .299 * rgb[0] + .587 * rgb[1] + .114 * rgb[2] > 200:
            rgb = tuple(int(value * .7) for value in rgb)
        icon = ImageOps.contain(icon, (side - 4, side - 4), Image.Resampling.LANCZOS)
        if not icons.get_icon(key).get("borderless"):
            halo = Image.new("RGBA", icon.size, (115, 119, 128) if appearance == "dark" else "white")
            halo.putalpha(icon.getchannel("A").filter(ImageFilter.MaxFilter(5)))
            outlined = Image.new("RGBA", icon.size)
            outlined.alpha_composite(halo)
            outlined.alpha_composite(icon)
            icon = outlined
        x, y = n % columns * side, n // columns * side
        atlas.paste(icon, (x + (side - icon.width) // 2, y + (side - icon.height) // 2))
        index[key] = dict(x=x, y=y, width=side, height=side, pixelRatio=2,
                          color=color, labelColor="#%02X%02X%02X" % rgb)
    directory = LIBRARY / "preview" / appearance
    directory.mkdir(parents=True, exist_ok=True)
    atlas.save(directory / "poi-sprite.png")
    (directory / "poi-sprite.json").write_text(json.dumps(index, sort_keys=True, indent=2) + "\n",
                                               encoding="utf-8", newline="\n")


if __name__ == "__main__":
    for mode in ("light", "dark"):
        build(mode)
