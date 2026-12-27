"""统一提取图标、建筑和区域着色使用的 POI 颜色。"""
from __future__ import annotations

import os
import sys

from PIL import Image

from ._paths import cn_icons_dir, icons_library_dir
from .services.poi.direct_mapping import load_mapping, entry_key


_RESOLVER_KEY = "poi_color_resolver"


def mix_color(rgb, amount: float, target=(255, 255, 255)):
    """将 RGB 颜色按指定比例混向目标色，默认提亮到白色。"""
    amount = min(max(float(amount), 0.0), 1.0)
    return tuple(round(c * (1 - amount) + t * amount) for c, t in zip(rgb, target))


def poi_contrast(buildings_cfg: dict) -> float:
    """零为底色，一为图标原色。"""
    tint = (buildings_cfg or {}).get("poi_tint", {}) or {}
    try:
        value = float(tint.get("contrast", 0.30))
    except (TypeError, ValueError):
        value = 0.30
    return min(max(value, 0.0), 1.0)


def poi_tint_base(style: dict) -> str:
    """深色底图用建筑默认色柔化图标颜色，旧主题保持混白。"""
    if style.get("canvas", {}).get("dark_overlays"):
        return style["buildings"]["default"]
    return "#FFFFFF"


def dominant_icon_rgb(image: Image.Image) -> tuple[int, int, int]:
    """从 POI 图标提取可见且饱和的前景色。"""
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    longest = max(rgba.size)
    if longest > 24:
        scale = 24.0 / longest
        rgba = rgba.resize(
            (max(1, int(round(rgba.width * scale))),
             max(1, int(round(rgba.height * scale)))),
            Image.Resampling.LANCZOS,
        )
    weighted = []
    fallback = []
    pixels = (rgba.get_flattened_data()
              if hasattr(rgba, "get_flattened_data") else rgba.getdata())
    for r, g, b, a in pixels:
        if a < 40:
            continue
        lo = min(r, g, b)
        if lo > 225:
            if not weighted:
                fallback.append((r, g, b, a / 255.0))
            continue
        saturation = max(r, g, b) - lo
        # 饱和像素确定徽标颜色，透明度防止抗锯齿边缘偏向透明背景。
        weight = (a / 255.0) * (0.35 + saturation / 255.0)
        weighted.append((r, g, b, weight))
    weighted = weighted or fallback
    if not weighted:
        return (80, 85, 100)
    total = sum(p[3] for p in weighted)
    return tuple(int(round(sum(p[i] * p[3] for p in weighted) / total))
                 for i in range(3))


class POIColorResolver:
    """解析映射的图标标识及提取出的前景色。"""

    def __init__(self, cfg: dict, *, mapping=None, colors: dict[str, tuple[int, int, int]] | None = None):
        icon_utils_dir = os.path.normpath(cn_icons_dir())
        if icon_utils_dir not in sys.path:
            sys.path.insert(0, icon_utils_dir)
        from poi_icon_utils import POIIconMap

        self.icons_dir = os.path.normpath(str(icons_library_dir("cn_icons")))
        catalog = os.path.join(self.icons_dir, "icons_map.json")
        appearance = cfg.get("appearance", "light")
        self.icon_map = POIIconMap(catalog,
                                   mapping_path=cfg.get("_poi_mapping_override"),
                                   appearance=appearance)
        # 单色线条仅用于图案，建筑与区域仍使用类别色。
        self._color_map = POIIconMap(catalog) if appearance == "line" else self.icon_map
        self.mapping = mapping if mapping is not None else load_mapping(cfg.get("_poi_mapping_override"))
        self.icon_map.direct_mapping = self.mapping
        self._color_map.direct_mapping = self.mapping
        self._colors = colors if colors is not None else {}

    def icon_rgb(self, icon_id: str) -> tuple[int, int, int]:
        cached = self._colors.get(icon_id)
        if cached is not None:
            return cached
        raw = self._color_map.render_icon(icon_id)
        rgb = dominant_icon_rgb(raw) if raw is not None else (80, 85, 100)
        self._colors[icon_id] = rgb
        return rgb

    def building_color(self, building, game=""):
        key = entry_key(game, getattr(building, "category_id", ""))
        entry = self.mapping.get(key)
        if entry is None:
            return None
        filename = entry["icons"].get(self.icon_map.library, "")
        return (key, self.icon_rgb(filename)) if filename else None


def get_poi_color_resolver(ctx):
    """返回渲染共用解析器，最多构造一次。"""
    resolver = ctx.shared.get(_RESOLVER_KEY)
    if resolver is not None:
        return resolver
    resolver = POIColorResolver({**(ctx.style.get("poi_icons", {}) or {}),
        "_poi_mapping_override": ctx.style.get("_poi_mapping_override")})
    ctx.shared[_RESOLVER_KEY] = resolver
    return resolver
