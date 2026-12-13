"""分两阶段选择需要显示的 POI 而不修改原始目录。"""
import math
from collections import defaultdict


CATEGORY_GRID_MULTIPLIER = {
    "airport": 2.0, "private_airport": 2.0, "train": 1.5,
    "park": 1.5, "highway_exit": 1.5, "highway_entrance": 1.5,
}

# 界面上的「POI 密度」档位 → (grid_size, max_per_cell)。
# 唯一事实源：预览装配（guir_backend）与 PNG 密度写回（_handler_poi_density）
# 都从这里取，不要各自照抄一份数值表。
POI_DENSITY_PRESETS = {
    "extremely_sparse": (300.0, 1),
    "very_sparse": (220.0, 1),
    "sparse": (150.0, 1),
    "standard": (100.0, 2),
    "dense": (70.0, 4),
    "very_dense": (50.0, 6),
    "extremely_dense": (35.0, 8),
}

_DENSITY_ALIASES = {"auto": "standard", "full": "dense"}


def poi_density_params(value) -> tuple[float, int]:
    """将预览密度级别规范化到保留的缩放感知网格预设。"""
    key = str(value or "standard").strip().casefold()
    key = _DENSITY_ALIASES.get(key, key)
    return POI_DENSITY_PRESETS.get(key, POI_DENSITY_PRESETS["standard"])


def filter_pois_by_distance(items, profile, *, allow_different_station_names=False):
    """按实体锚点筛选 PNG 候选对象而不修改目录；身份已在此之前解析，距离筛选只选显示代表。"""
    def rank(item):
        return (item.name_source != "custom", -item.priority, item.category,
                item.poi_id, item.world_x, item.world_z)

    class SpatialSelection:
        def __init__(self, radius):
            self.radius = max(radius, 1e-6)
            self.radius_sq = radius ** 2
            self.cells = defaultdict(list)

        def cell(self, item):
            return math.floor(item.world_x / self.radius), math.floor(item.world_z / self.radius)

        def nearby(self, item):
            cx, cz = self.cell(item)
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for other in self.cells.get((cx + dx, cz + dz), ()):
                        ddx = item.world_x - other.world_x
                        ddz = item.world_z - other.world_z
                        if ddx * ddx + ddz * ddz < self.radius_sq:
                            return True
            return False

        def add(self, item):
            self.cells[self.cell(item)].append(item)

    groups = profile["groups"]
    distances = {group: cfg["distance_m"] for group, cfg in groups.items()
                 if group != "area" and cfg.get("distance_filter_enabled", False)
                 and cfg["distance_m"] > 0}
    selected = []
    by_group = defaultdict(list)
    for item in items:
        if item.poi_group in distances:
            by_group[item.poi_group].append(item)
        else:
            selected.append(item)

    for group, members in by_group.items():
        distance = distances[group]
        protect_names = group == "ordinary" or (group == "transit" and not allow_different_station_names)
        named = defaultdict(list)
        unnamed = defaultdict(list)
        for item in members:
            kind = item.kind or item.category
            if protect_names and item.strong_name:
                named[kind, item.strong_name].append(item)
            else:
                unnamed[kind].append(item)

        # 有名对象只与同名者竞争。无名对象还需避开同类的所有已选名称。
        by_kind = {}
        for (kind, _), candidates in named.items():
            spatial = SpatialSelection(distance)
            for item in sorted(candidates, key=rank):
                if spatial.nearby(item):
                    continue
                spatial.add(item)
                selected.append(item)
                if kind in unnamed:
                    if kind not in by_kind:
                        by_kind[kind] = SpatialSelection(distance)
                    by_kind[kind].add(item)
        for kind, candidates in unnamed.items():
            spatial = by_kind.get(kind) or SpatialSelection(distance)
            for item in sorted(candidates, key=rank):
                if not spatial.nearby(item):
                    spatial.add(item)
                    selected.append(item)

    return sorted(selected, key=rank)


def select_pois(items, *, grid_size, max_per_cell, origin=(0, 0),
                pixel_scale=1.0, distance_px=0.0, overrides=None,
                pixels_per_world=1.0):
    """先按类别网格选择，再限制各子图层合并后的网格数量；坐标以最终输出像素计。"""
    items = list(items)
    # 一代区域保留原有豁免；二代大量子区域需随缩放遵守同一显示配额。
    areas, candidates = [], []
    for item in items:
        exempt = (str(getattr(item, "semantic_level", "")).upper() == "AREA"
                  and not str(getattr(item, "icon_id", "")).startswith("cs2::"))
        (areas if exempt else candidates).append(item)
    items = candidates
    if grid_size <= 0:
        return [*areas, *items]
    if max_per_cell <= 0:
        return areas
    rules = overrides or {}
    base = max(grid_size, distance_px, 1.0)

    def rank(p):
        # 玩家命名属于地图身份；仍遵守缩放和网格限制，但同格竞争时优先显示命名对象。
        parent_rank = bool(getattr(p, "parent_poi_id", ""))
        return (parent_rank, p.name_source != "custom", -p.priority, p.category,
                p.px, p.py, p.label, p.icon_id, p.source)

    def cell(p, size):
        return (math.floor(round((p.px-origin[0])/pixel_scale/size, 10)),
                math.floor(round((p.py-origin[1])/pixel_scale/size, 10)))

    groups = defaultdict(list)
    for p in items:
        groups[p.category].append(p)
    selected, bypass = [], []
    for category, candidates in sorted(groups.items()):
        rule = rules.get(category, {})
        if not isinstance(rule, dict):
            rule = {"distance": rule}
        if not rule.get("enabled", rule.get("merge_enabled", True)):
            bypass.extend(candidates)
            continue
        local_distance = rule.get("distance", rule.get("distance_m", rule.get("merge_distance", 0)))
        try:
            local_distance = max(0.0, float(local_distance)) * pixels_per_world
        except (TypeError, ValueError):
            local_distance = 0.0
        size = max(base, grid_size * CATEGORY_GRID_MULTIPLIER.get(category, 1), local_distance)
        cells = set()
        for p in sorted(candidates, key=rank):
            key = cell(p, size)
            if key not in cells:
                cells.add(key)
                selected.append(p)
    result = []
    cells = defaultdict(set)
    for p in sorted(selected, key=rank):
        categories = cells[cell(p, base)]
        if p.category not in categories and len(categories) < max_per_cell:
            categories.add(p.category)
            result.append(p)
    return sorted([*areas, *result, *bypass], key=rank)
