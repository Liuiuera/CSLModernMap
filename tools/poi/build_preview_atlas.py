"""更新内置图稿后运行此脚本，生成预览和离线网页共用的完整图集。"""
import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "assets" / "cn_icons"
sys.path[:0] = [str(ROOT / "dev" / "CSLModernMapRenderer"), str(LIBRARY)]
from csmodernmap.poi_color import dominant_icon_rgb
from poi_icon_utils import POIIconMap


def build(appearance):
    icons = POIIconMap(LIBRARY / "icons_map.json", appearance=appearance)
    color_icons = POIIconMap(LIBRARY / "icons_map.json") if appearance == "line" else icons
    files = sorted(info["file"] for info in icons.icons)
    side, columns = 48, 16
    atlas = Image.new("RGBA", (columns * side, ((len(files) + columns - 1) // columns) * side))
    index = {}
    for n, key in enumerate(files):
        icon = icons.render_icon(key)
        color = rgb = dominant_icon_rgb(icon if color_icons is icons else color_icons.render_icon(key))
        if .299 * rgb[0] + .587 * rgb[1] + .114 * rgb[2] > 200:
            rgb = tuple(int(value * .7) for value in rgb)
        # 使用图稿自身的描边，给抗锯齿边缘留出空间。
        icon = ImageOps.contain(icon, (side - 4, side - 4), Image.Resampling.LANCZOS)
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
    parser = argparse.ArgumentParser(description=__doc__)
    modes = ("light", "dark", "line")
    parser.add_argument("--appearance", choices=modes)
    args = parser.parse_args()
    for mode in (args.appearance,) if args.appearance else modes:
        build(mode)
