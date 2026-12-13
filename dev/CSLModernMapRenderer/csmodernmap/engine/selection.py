"""城市目录与地图范围。选区使用世界坐标，手选范围按全图比例持久化。"""
from types import SimpleNamespace
import uuid

from ..export_region import normalize_bounds
from ..i18n import tr
from ..layers.district_layer import visible_administrative_districts
from ..map_extent import document_city_bounds, square_region
from ..map_overview import build_map_overview
from ..regions import most_prosperous_window_by_size
from ..render_jobs import RegionPolicy

RANGE_N_MIN, RANGE_N_MAX = 1, 9
RANGE_ANCHORS = ("center", "busiest")


def range_from_legacy(value) -> tuple[int, str]:
    """旧配置可能保存模式名，也可能保存当时界面的中英文选项。"""
    name = str(value or "").strip().casefold()
    if name in {"center5", "城市中心 5×5", "city centre 5×5", "5×5 地图中心"}:
        return 2, "center"
    if name in {"best3", "繁华区域 3×3", "busiest area 3×3", "3×3 繁华地带"}:
        return 3, "busiest"
    return 1, "center"


def districts(document):
    return visible_administrative_districts(document) if document is not None else ()


def parks(document):
    return (zone for zone in getattr(document, "park_zones", ())
            if str(zone.type_label or "").strip().lower() not in {"", "none", "0"})


def region_renderable(item):
    if getattr(item, "grid_points", None):
        return True
    boundary = getattr(item, "boundary", None)
    return len(getattr(boundary, "points", boundary) or ()) >= 3


def region_catalog(document):
    def rows(items, prefix):
        result = []
        for item in items:
            ident = int(item.id)
            name = getattr(item, "name", None)
            title = str(getattr(name, "text", name) or "").strip()
            result.append({"id": ident, "name": title or f"{prefix} {ident}",
                           "type": str(getattr(item, "type_label", "") or "").strip(),
                           "available": region_renderable(item)})
        return sorted(result, key=lambda row: (row["name"].casefold(), row["id"]))

    district_rows = rows(districts(document), tr("ui.guir_backend.region_catalog.4f56683e73"))
    park_rows = rows(parks(document), tr("ui.guir_backend.region_catalog.06f15683dd"))
    return {"districts": district_rows, "parks": park_rows,
            "district_available": any(row["available"] for row in district_rows),
            "park_available": any(row["available"] for row in park_rows)}


def reset_region_selection(backend):
    backend.facility_poi_overrides = {}
    backend.district_ids = {item.id for item in districts(backend.document)}
    backend.park_ids = {item.id for item in parks(backend.document)}


def set_region_selection(backend, group, ids):
    if group not in ("districts", "parks"):
        return False
    items = districts if group == "districts" else parks
    selected = set(ids).intersection(item.id for item in items(backend.document))
    if group == "districts":
        backend.district_ids = selected
    else:
        backend.park_ids = selected
    return True


def tile_selection(saved, grid, world):
    row = saved.get(grid.game) if grid else None
    if not isinstance(row, dict):
        return None
    tiles, anchor = row.get("tiles"), row.get("anchor", "center")
    if type(tiles) is not int or not 0 <= tiles <= 256 or anchor not in (*RANGE_ANCHORS, "manual"):
        return None
    selection = {"tiles": min(tiles, grid.limit(world)), "anchor": anchor}
    if anchor == "manual":
        try:
            bounds = normalize_bounds(row.get("bounds", ()))
        except (TypeError, ValueError):
            return None
        if not all(0 <= v <= 1 for v in bounds):
            return None
        selection["bounds"] = bounds
    return selection


def tile_record(grid, world, tiles, anchor, bounds):
    if grid is None or type(tiles) is not int or not 0 <= tiles <= grid.limit(world):
        raise ValueError("tile range exceeds this document's available extent")
    if anchor not in (*RANGE_ANCHORS, "manual"):
        raise ValueError(f"unknown range anchor: {anchor!r}")
    result = {"tiles": tiles, "anchor": anchor}
    if anchor == "manual":
        x, z, right, top = world
        a, b, c, d = normalize_bounds(bounds, world)
        result["bounds"] = ((a-x)/(right-x), (b-z)/(top-z), (c-x)/(right-x), (d-z)/(top-z))
    return result


def resolve_range(document, world, grid, selection, legacy_n, legacy_anchor):
    x, z, right, top = world
    width, height = right - x, top - z
    span = min(width, height)
    if span <= 0:
        return None, False, None
    if selection is None:
        # 老配置记录的是全图边长的除数，首次选用地块前保持物理范围。
        count = max(RANGE_N_MIN, min(RANGE_N_MAX, int(legacy_n or 1)))
        if count == 1:
            return document_city_bounds(document), False, None
        side, anchor = span / count, legacy_anchor
    else:
        count, anchor = selection["tiles"], selection["anchor"]
        if anchor == "manual":
            a, b, c, d = selection["bounds"]
            return (x+a*width, z+b*height, x+c*width, z+d*height), False, None
        if not count:
            return tuple(world), False, None
        side = min(span, count * grid.tile_m)
    if anchor == "busiest":
        return None, False, RegionPolicy(kind="most_prosperous", tiles=count, side_m=side).to_dict()
    return square_region(world, side), False, None


def busiest(document, world, side):
    x, z, right, top = world
    terrain = SimpleNamespace(width=right-x, height=top-z, origin_x=x, origin_z=z, cell=1)
    buildings = [SimpleNamespace(points=b.footprint.points) for b in getattr(document, "buildings", ())]
    return most_prosperous_window_by_size(SimpleNamespace(terrain=terrain, buildings=buildings), side)


class Selection:
    def __init__(self, backend, folder):
        self.backend = backend
        self.folder = folder
        self.catalog = None

    def commands(self):
        return {
            "getBuildingCatalog": self.buildings,
            "getBuildingHighlight": lambda p: self._catalog(p).highlight(p.get("category")),
            "getBuildingSelection": lambda p: self._catalog(p).selection(
                p.get("buildingId"), self.backend.current_style_data()),
            "getRegionCatalog": self.regions,
            "setRegionSelection": self.select,
            "getRangeProfile": lambda _: self.profile(),
            "getRangePreset": self.preset,
            "setRangeSelection": self.set_range,
            "pickRandomRegion": lambda p: {"bounds": self.backend.pick_random_preview_region(
                scene=p.get("scene", "overall"), seed=p.get("seed"))},
        }

    def _catalog(self, params):
        from ..building_catalog import BuildingCatalog
        if not self.backend.has_document:
            raise RuntimeError(tr("ui.winui_engine.dispatch.ae3f8c8a07"))
        names = params.get("useGameNames", bool(self.backend.poi_game_names))
        if type(names) is not bool:
            raise ValueError("useGameNames must be a boolean")
        if self.catalog is None or self.catalog.document is not self.backend.document:
            self.catalog = BuildingCatalog(self.backend.document, names)
        else:
            self.catalog.names.use_game_names = names
        return self.catalog

    def buildings(self, params):
        catalog = self._catalog(params)
        return {"items": catalog.rows(self.backend.current_style_data()), "useGameNames": catalog.names.use_game_names}

    def regions(self, params):
        return {**self.backend.region_catalog(), "district_ids": sorted(self.backend.district_ids or ()),
                "park_ids": sorted(self.backend.park_ids or ())}

    def select(self, params):
        if not self.backend.set_region_selection(params["group"], params["ids"]):
            raise ValueError("unknown region group")
        return {"updated": True}

    def preset(self, params):
        grid = self.backend.range_tile_grid()
        world = self.backend.world_rect()
        n, anchor = int(params["tiles"]), str(params["anchor"])
        if grid is None or not 1 <= n <= grid.limit(world):
            raise ValueError("invalid range tile count")
        side = n * grid.tile_m
        if anchor == "center":
            return {"bounds": square_region(world, side)}
        if anchor == "busiest":
            return {"bounds": busiest(self.backend.document, world, side)}
        raise ValueError("invalid range anchor")

    def set_range(self, params):
        bounds = params.get("bounds")
        if bounds is not None:
            bounds = normalize_bounds(bounds, self.backend.world_rect())
        self.backend.set_tile_range(int(params["tiles"]), str(params["anchor"]), bounds=bounds)
        return self.profile()

    def profile(self):
        backend = self.backend
        if not backend.has_document:
            return {"available": False}
        grid = backend.range_tile_grid()
        world, city = backend.world_rect(), document_city_bounds(backend.document)
        result = {"available": grid is not None, "worldBounds": world, "cityBounds": city}
        if grid is None:
            return result
        limit = grid.limit(world)
        return {**result, "game": grid.game, "limit": limit,
                "presets": [n for n in grid.presets if n <= limit],
                "hasOutside": backend.has_outside_terrain(), "previews": self._overviews(city, world)}

    def _overviews(self, city, world):
        # 地块选择只改变选框。底图输入与 map_overview.build_map_overview 保持一致。
        backend = self.backend
        style = backend.current_style_data()
        cache = getattr(backend.session, "service_cache", None)
        inputs = (city, world, style.get("canvas", {}).get("background"),
                  style.get("terrain", {}).get("elevation_colors"), style.get("water", {}).get("color"))
        paths = cache.get("range.overviews", inputs) if cache is not None else None
        if paths is None or not all(path.is_file() for path in paths.values()):
            paths = {}
            for area in dict.fromkeys((city, world)):
                path = self.folder / f"range-{uuid.uuid4().hex}.png"
                build_map_overview(backend.document, area, style).save(path)
                paths[area] = path
            if cache is not None:
                cache.keep_only("range.overviews", inputs)
                cache.put("range.overviews", inputs, paths)
        return {"city": paths[city].as_uri(), "world": paths[world].as_uri()}
