"""城市目录与地图范围。选区使用世界坐标。"""
import uuid

from ..i18n import tr
from ..layers.district_layer import visible_administrative_districts
from ..map_extent import document_city_bounds, square_region
from ..map_overview import build_map_overview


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
        n = int(params["tiles"])
        if grid is None or not 1 <= n <= grid.limit(world):
            raise ValueError("invalid range tile count")
        return {"bounds": square_region(world, n * grid.tile_m)}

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
