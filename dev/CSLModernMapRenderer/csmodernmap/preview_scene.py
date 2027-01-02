"""从 DocumentSession 增量编译 MapLibre 预览场景。"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from contextlib import ExitStack
from functools import lru_cache
from math import hypot, log2
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import pixel_sizes
from .building_categories import building_categories, inherit_outer_poi_colors
from .built_area import built_surface_options
from .theme_contract import area_coverage
from .services.forest import DEFAULT_COVERAGE, EDGE as FOREST_EDGE, forest_grid
from .city_growth import GrowthIndex, validate_stage
from .i18n import tr
from .map_extent import layer_grid_bounds, overview_min_zoom
from .performance import perf_span, measured
from .preview_geojson import (
    METERS_PER_DEGREE, geo_bounds, world_to_geo, _feature, building_anchors, road_anchors,
    _json_bytes, _ordered_road_features, _polygon_geometry,
    _polygons, _region_geometry, _preview_area_square_meters, _rail_features, _ring_geometries,
    _street_label_features, _write_geojson,
    _line_geometry as _line_geometry, _road_chain_feature as _road_chain_feature,
    _road_chains as _road_chains, _road_surface_feature as _road_surface_feature,
    _traffic_collection as _traffic_collection, _traffic_features as _traffic_features,
)
from .road_geometry import ROAD_ORDER_VERSION
from .preview_server import PreviewSceneBundle, PreviewSceneServer as PreviewSceneServer
from .preview_theme import (
    preview_theme, road_theme as road_theme,
    _transit_label_style as _transit_label_style,
)
from .style import style_scalar
from .view_settings import DEFAULT_STATION_MERGE_ENABLED, DEFAULT_STATION_MERGE_RANGE


SCHEMA_VERSION = 1
_WATER_PREVIEW_VERSION = 3
_WATER_PREVIEW_UPSCALE = 4
# 保留 CS1 1081² 网格的四倍采样，CS2 4096² 网格使用原始分辨率。
_WATER_PREVIEW_MAX_GRID_EDGE = 1081 * _WATER_PREVIEW_UPSCALE
_WATER_PREVIEW_RDP = 3.0
_WATER_PREVIEW_CHAIKIN = 2
_WATER_PREVIEW_MIN_AREA = 45.0
_BUILT_PREVIEW_CHAIKIN_MAX = 2


def _preview_render_stack() -> tuple[str, ...]:
    """从共享图层目录读取实际绘制顺序。"""
    from .layers.registry import painter_order_keys

    return painter_order_keys()


def _enum_text(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _preview_transit_params(style, options):
    from .transit_context import transit_job_params

    data = getattr(style, "data", style) or {}
    transport_cfg = data.get("transports", {}) or {}
    enabled = transport_cfg.get("enabled")
    raw_types = options.get("transit_types", enabled if isinstance(enabled, (list, tuple)) else None)
    raw_lines = next(
        (options[key] for key in
         ("transit_line_ids", "enabled_line_ids", "line_ids")
         if key in options),
        transport_cfg.get("enabled_line_ids", transport_cfg.get("line_ids")),
    )
    return transit_job_params(
        transport_cfg, raw_types, raw_lines,
        merge={"merge_enabled": bool(options.get("station_merge_enabled", DEFAULT_STATION_MERGE_ENABLED)),
               "merge_range": float(options.get("station_merge_range", DEFAULT_STATION_MERGE_RANGE))},
        auto_color="transit_color_mode" not in options and bool(transport_cfg.get("auto_color", True)))


def _preview_water_upscale(document) -> int:
    water = document.terrain.water_depth.values
    if water is None:
        return _WATER_PREVIEW_UPSCALE
    return max(1, min(_WATER_PREVIEW_UPSCALE,
                      _WATER_PREVIEW_MAX_GRID_EDGE // max(water.shape)))


def _poi_stop_members(item) -> dict:
    if item.source.kind == "stop":
        members = [ref[5:] for ref in item.derived_from if ref.startswith("stop:")]
        if len(members) > 1:
            return {"memberStopIds": members}
    return {}


def _apply_poi_density(features, cfg):
    """在预览器的整数缩放级别复用正式的两阶段筛选器。"""
    from types import SimpleNamespace
    from .layers.poi_density import select_pois, poi_density_params
    profile = cfg.get("active_profile", {})
    modern = bool(profile.get("view"))
    enabled = profile.get("density_enabled", True) if modern else cfg.get("visual_merge_enabled", True)
    candidates = []
    for feature in features:
        props = feature["properties"]
        props["visibleZooms"] = []
        if props.get("iconStatus") in {"missing", "hidden", "empty", "orphan"}:
            continue
        if not enabled:
            props["visibleZooms"] = [zoom for zoom in range(25) if zoom >= props["minZoom"]]
            continue
        lng, lat = feature["geometry"]["coordinates"]
        candidates.append(SimpleNamespace(
            x=lng*METERS_PER_DEGREE, y=-lat*METERS_PER_DEGREE, props=props,
            priority=props["priority"], category=props["category"],
            name_source=props.get("nameSource", "fallback").lower(), label=props["name"],
            icon_id=props["iconKey"], source=props["poiId"],
            semantic_level=props.get("semanticLevel", "BUILDING")))
    if not candidates:
        return
    if modern:
        grid, limit = poi_density_params(profile.get("density_tier", "standard"))
        distance = 0
    else:
        grid, limit = style_scalar(cfg.get("grid_size"), 100), int(cfg.get("max_per_cell", 2))
        distance = float(cfg.get("visual_merge_distance", cfg.get("merge_distance", 48)))
    for zoom in range(25):
        ppm = 2**zoom / 156543.03392804097
        items = []
        for item in candidates:
            if zoom >= item.props["minZoom"]:
                item.px, item.py = item.x*ppm, item.y*ppm
                items.append(item)
        for item in select_pois(items, grid_size=grid, max_per_cell=limit, distance_px=distance*ppm,
                                pixels_per_world=ppm, overrides=cfg.get("merge_overrides", {})):
            item.props["visibleZooms"].append(zoom)


def _building_detail_category(building) -> str:
    """离线简洁画质按建筑用途保留较远处的地标。"""
    text = f"{building.service} {_enum_text(building.role)}".lower()
    for needle, category in (("residential", "residential"),
                             ("commercial", "commercial"),
                             ("industrial", "industrial"),
                             ("office", "office"),
                             ("transport", "publictransport"),
                             ("beautification", "green")):
        if needle in text:
            return category
    return "public"


@measured("preview.builtArea.texture")
def _write_distance_texture(root: Path, field, revision: int) -> dict:
    """写出可供 WebGL 线性采样的有符号距离纹理。"""
    from .preview_terrain import encode_rg16
    step_meters = 1.0
    distance = np.asarray(field.data, dtype=np.float32)
    filename = "built-area-surface.png"
    encode_rg16(np.rint(distance / step_meters) + 32768.0).save(
        root / filename, format="PNG", compress_level=3)
    return {
        "url": f"{filename}?revision={revision}",
        "encoding": "signed-distance-rg16",
        "zero": 32768.0,
        "stepMeters": step_meters,
        "sampling": "linear",
    }


def _preview_poi_params(data, options, selection):
    from dataclasses import replace
    from .services.poi import POIJobParams

    cfg = data.get("poi_icons", {})
    params = POIJobParams.from_style(data)
    params = replace(params,
        transit_types=options.get("poi_transit_types", selection.enabled_types),
        transit_line_ids=options.get("poi_transit_line_ids", selection.enabled_line_ids))
    transit_cfg = {**cfg, "active_profile": cfg.get("transit_profile", cfg.get("active_profile"))}
    transit_params = POIJobParams.from_style({**data, "poi_icons": transit_cfg}, scope="transit")
    return params, replace(transit_params,
        min_priority=0, categories=(),
        transit_types=selection.enabled_types,
        transit_line_ids=selection.enabled_line_ids)


def _road_signature_inputs(data):
    roads = data["roads"]
    return {
        "pixelGeometryVersion": 2, "orderVersion": ROAD_ORDER_VERSION,
        "accurateIntersections": bool(roads.get("accurate_intersections", True)),
        "footprintFactors": sorted((f"{level}:{mode}", factor) for (level, mode), factor
                                   in pixel_sizes.footprint_factors(roads).items()),
    }


def _require_present_scene(options):
    if "growthStage" in options and validate_stage(options["growthStage"]) != 100:
        raise ValueError("Preview scenes only support growthStage=100. Use city growth replay for earlier stages.")


def preview_source_signatures(style, options, *, prepare=False):
    """只把几何依赖计入数据身份，绘制和可见性变化不重新编译数据。"""
    _require_present_scene(options)
    data = getattr(style, "data", style)
    from .satellite_filter import image_key
    from .services.poi.direct_mapping import load_mapping_snapshot
    # 导出时用户映射可能冻结到临时目录。只让生效内容参与分源身份。
    snapshot = load_mapping_snapshot(data.get("_poi_mapping_override"))
    mapping = snapshot.fingerprint
    job = _preview_transit_params(style, options)
    built_cfg = data.get("built_area", {})
    surface = built_surface_options(built_cfg)
    if surface is None:
        built = {k: v for k, v in built_cfg.items() if k not in {"color", "opacity", "enabled"}}
        built["webglChaikinMax"] = _BUILT_PREVIEW_CHAIKIN_MAX
    else:
        built = {"surfaceSchema": "surface-v1", **surface}
    from dataclasses import replace
    params, transit_params = _preview_poi_params(data, options, job)
    cfg = data.get("poi_icons", {})
    poi_resources = {key: cfg.get(key) for key in ("icons_dir", "appearance", "sprite")}
    poi_density = {key: cfg.get(key) for key in (
        "visual_merge_enabled", "grid_size", "max_per_cell",
        "visual_merge_distance", "merge_distance")}
    # 目录、密度和图集依赖数据；文字样式、显示尺寸和显隐由 Viewer 即时应用。
    def density_signature(params):
        profile = params.active_profile
        return [profile.get(key) for key in ("view", "density_enabled", "density_tier")]

    poi = {
        "catalog": params.fingerprint, "profileDensity": density_signature(params),
        **poi_resources, **poi_density,
        **{key: cfg.get(key) for key in (
            "use_game_names", "hidden_categories", "facility_selection",
            "facility_hierarchy",
        )},
    }
    water_geometry = {"version": _WATER_PREVIEW_VERSION,
                      "upscale": _WATER_PREVIEW_UPSCALE,
                      "maxGridEdge": _WATER_PREVIEW_MAX_GRID_EDGE,
                      "rdp": _WATER_PREVIEW_RDP,
                      "chaikin": _WATER_PREVIEW_CHAIKIN,
                      "minArea": _WATER_PREVIEW_MIN_AREA}
    transport = data.get("transports") or {}
    selection = {"types": job.enabled_types, "line_ids": job.enabled_line_ids}
    satellite = options.get("satelliteReady", False)
    dependencies = {
        "satellite": [satellite, image_key(data) if satellite else None],
        "terrain": [data.get("terrain", {}), options.get("terrain", {}), options.get("bounds")],
        "roads": _road_signature_inputs(data),
        "builtArea": built,
        "pois": ["line-membership-v3", "search-place-v2", poi,
                 selection,
                 options.get("poi_transit_types"), options.get("poi_transit_line_ids"),
                 options.get("poi_hidden_categories"),
                 mapping],
        # 公共交通视图的图标只来自线路站点；普通地图的 POI 设置不能裁剪或使其失效。
        "transitViewPois": [
            replace(transit_params, show_decorative_pois=True).fingerprint, density_signature(transit_params),
            cfg.get("use_game_names", False),
            cfg.get("facility_selection", {}),
            cfg.get("facility_hierarchy", {}),
            "line-stop-icons-v4", "search-place-v2",
            mapping,
            poi_resources,
        ],
        "transit": ["bus-corridors-v3", selection, options.get("transit_color_mode"),
                    (transport.get("transit_view") or {}).get("composite_corridors", True),
                    {key: cfg.get("color") for key, cfg in transport.get("types", {}).items()},
                    job.grouping.__dict__, job.station_merge.__dict__,
                    job.auto_color, job.palette if job.auto_color else ()],
        "stations": [selection, job.station_merge.__dict__, job.grouping.__dict__],
        "districts": [
            "navigation-anchor-v1",
            "district-palette-index-v1",
            "facility-union-v1",
            sorted(options.get("district_ids") or []),
            sorted(options.get("park_ids") or []),
            options.get("district_ids") is None,
            options.get("park_ids") is None,
            {key: data.get("district", {}).get(key)
             for key in ("smooth_blur", "smooth_iters", "contour_upscale", "vector_smoothing")},
            {key: data.get("zone", {}).get(key)
             for key in ("smooth_blur", "smooth_iters", "contour_upscale", "vector_smoothing")},
        ],
    }
    dependencies["zones"] = dependencies["districts"]
    poi_icon_colors = {key: cfg[key] for key in (*poi_resources, "icon_overrides") if key in cfg}
    dependencies["buildings"] = ["navigation-anchor-v1", "search-place-v2", "building-interiors-v3", poi_icon_colors,
                                 mapping, cfg.get("use_game_names", False)]
    dependencies["functionalAreas"] = [
        "density-v1", area_coverage(data.get("buildings", {})), poi_icon_colors, mapping]
    dependencies["naturalLandscape"] = "cs1-allowlist-v1"
    for key in ("buildings", "pois", "functionalAreas"):
        dependencies[key].append("natural-landscape-v1")
    dependencies["traffic"] = "edge-bands-v3"
    dependencies["railway"] = "physical-track-road-tram-v2"
    dependencies["forest"] = ["forest-v1", data.get("forest", {}).get("coverage", DEFAULT_COVERAGE)]
    # labels.geojson 始终携带完整的道路和行政区文字。显示开关由
    # preview_theme 的轻量展示状态控制，不能让开关文字触发场景重编译。
    dependencies["labels"] = {"schema": "native-street-lines-v5-owned-names"}
    dependencies["water"] = [water_geometry, options.get("bounds")]
    from .services.station import load_station_sidecar_if_present
    fix = load_station_sidecar_if_present(options.get("sourceMap")) or False
    if fix:
        correction = hashlib.sha256(_json_bytes(fix.to_dict())).hexdigest()
        for key in ("stations", "transit", "pois", "transitViewPois"):
            dependencies[key].append(correction)
    signatures = {key: hashlib.sha256(_json_bytes(value)).hexdigest() for key, value in dependencies.items()}
    if prepare:
        # 编译线程直接消费参与本次签名的参数，避免二次读取配置。
        options.update(sourceSignatures=signatures,
                       mappingSnapshot=snapshot, stationFix=fix,
                       transitJob=job, poiJobs=(params, transit_params))
    return signatures


def _building_icon_color(item, resolver, game):
    resolved = resolver.building_color(item, game)
    return "#%02X%02X%02X" % resolved[1] if resolved else None


def _building_properties(item, name, color_category, resolver, game):
    return dict(buildingId=item.id, category=_building_detail_category(item), name=name,
                categoryId=item.category_id, categoryName=item.category_name,
                categoryLocale=item.category_locale, colorCategory=color_category,
                height_m=item.height_m, base_elevation_m=item.base_elevation_m,
                height_source=item.height_source, stationId=item.station_id,
                poiColor=_building_icon_color(item, resolver, game))


def _place_properties(document, names):
    """搜索和详情共用原生名称及地址，不受地图文字开关影响。"""
    areas = {d.id: d.name.text for d in document.districts if not d.is_background}

    def properties(item):
        title = names.building(item, use_game_names=True).text
        address = item.address
        if item.access_segment_id is not None:
            road = document.network(item.access_segment_id)
            if road is not None:
                address = road.display_name or road.game_name
        props = {}
        if title:
            props["placeName"] = title
        if address:
            props["address"] = address
        if district := areas.get(item.district_id):
            props["districtName"] = district
        if area := areas.get(item.area_id):
            props["areaName"] = area
        return props

    return properties
# 二代原始对象名。保留地面填色和选择轮廓，只跳过三维拉伸。
_CS2_GROUND_ONLY = frozenset({
    "CargoHarbor01 mesh 0",
    "FootballField01", "FootballFieldDecal01",
    "AmericanFootballField01", "AmericanFootballFieldDecal01",
})


def _building_features(session, options, building_names, color_resolver):
    from .natural_landscape import is_natural_landscape

    document = session.document
    game = document.metadata.origin.game.lower()
    with perf_span(options.get("performance"), "preview.facilities.catalog"):
        catalog = session.facility_catalog()
    facility_container_ids = session.facility_container_ids()
    buildings = []
    categories = building_categories(document)
    place_properties = _place_properties(document, building_names)
    for item in document.buildings:
        if int(item.id) in facility_container_ids or is_natural_landscape(item, game):
            continue
        geometry = _polygon_geometry(item.footprint.points)
        if geometry is None:
            continue
        selected_name = building_names.building(item)
        group = catalog.group_for_building(item.id)
        if group:
            level = _enum_text(group.semantic_level)
            parent = group.id if level == "FACILITY" else group.parent_group_id
            semantic_level, group_id, parent_poi_id = level, str(group.id), str(parent or "")
            area_id = group.source_zone_id
            group_member_count, group_root_count = len(group.member_building_ids), len(group.root_building_ids)
        else:
            semantic_level, group_id, parent_poi_id = "BUILDING", "", ""
            area_id = catalog.building_zone_id.get(item.id)
            group_member_count = group_root_count = 0
        props = _building_properties(item, selected_name.text, categories[item.id], color_resolver, game)
        # 二代模型拆出的几何部件与隐藏的主楼是同一个地点。
        if item.geometry_source == "cs2:mesh-bounds" and item.parent_id in facility_container_ids:
            props["placeBuildingId"] = item.parent_id
            props.update(place_properties(building_names.buildings[item.parent_id]))
        else:
            props.update(place_properties(item))
        if game == "cs2" and item.name in _CS2_GROUND_ONLY:
            props["extrusionTop"] = 0
        buildings.append(_feature(
            f"building:{item.id}", geometry,
            **props,
            role=_enum_text(item.role), nameSource=selected_name.source, semanticLevel=semantic_level,
            groupId=group_id, parentPoiId=parent_poi_id,
            areaId=area_id, groupMemberCount=group_member_count,
            groupRootCount=group_root_count,
            geometryRole="building"))
    _order_building_interiors(buildings, session.building_interiors(), game)
    building_anchors(buildings)
    index = GrowthIndex.for_session(session)
    if index.available:
        for feature in buildings:
            feature["growthStart"] = index.buildings.get(feature["properties"]["buildingId"], 100)
    return buildings


def _order_building_interiors(buildings, interiors, game):
    """仅在同一外框占用的位置内调整填色顺序，保留各建筑自己的标识和语义。"""
    if not interiors:
        return
    positions = {outer: [] for outer, _ in interiors.values()}
    colors = {}
    for index, feature in enumerate(buildings):
        key = feature["properties"]["buildingId"]
        outer, depth = interiors.get(key, (key, 0))
        if outer in positions:
            positions[outer].append((index, depth, feature))
            if color := feature["properties"]["poiColor"]:
                colors[key] = color
    inherit_outer_poi_colors(interiors, colors)
    for outer, members in positions.items():
        ordered = sorted(members, key=lambda item: item[1])
        base = ordered[0][2]["properties"]
        base["poiColor"] = colors.get(outer)
        for (index, _, _), (_, depth, feature) in zip(members, ordered):
            buildings[index] = feature
            if depth:
                props = feature["properties"]
                props.update(innerDepth=depth, outerPoiColor=base["poiColor"],
                             outerColorCategory=base["colorCategory"])
                # 地形已提供地面高程。构件只叠加相对最外层的标高差，地面框不作基座。
                if (game == "cs2" and base.get("extrusionTop", base["height_m"])
                        and props.get("extrusionTop", props["height_m"])):
                    offset = props["base_elevation_m"] - base["base_elevation_m"]
                    if offset:
                        props["extrusionBase"] = max(0, offset)
                        props["extrusionTop"] = max(0, offset + props["height_m"])


def _compile_built_area(session, root, revision, sources, options):
    cfg = options["style"].get("built_area", {})
    surface = built_surface_options(cfg)
    if surface:
        model = session.surface_model(surface)
        descriptor = _write_distance_texture(
            root, model.built_area_distance, revision)
        descriptor.update({
            "cacheKey": model.cache_key,
            "schemaVersion": model.schema_version,
            "worldBounds": list(model.world_transform.bounds),
        })
        options["surfaceFields"]["builtArea"] = descriptor
        sources.pop("builtArea", None)
    else:
        from .built_area import _poly_area, built_area_outlines
        from .path_model import chaikin
        rings = built_area_outlines(
            session.document, **{key: cfg[key] for key in (
                "cell_meters", "buffer_meters", "exclude_services",
                "include_parks", "contour_upscale", "smooth_blur")
                if key in cfg})
        smooth_iters = min(
            _BUILT_PREVIEW_CHAIKIN_MAX,
            max(0, int(cfg.get("smooth_iters", 4) or 0)))
        rings = [smooth for ring in rings
                 for smooth in (chaikin(ring, smooth_iters),)
                 if _poly_area(smooth) > 1e-6]
        built = [_feature(
            f"built:{i}", geometry, geometryRole="built-area")
            for i, geometry in enumerate(_ring_geometries(rings))]
        _write_geojson(root, "builtArea", built, revision, sources)
        options["surfaceFields"].pop("builtArea", None)


def _water_features(document, raster_session):
    water_features = []
    from .built_area import _poly_area
    from .layers.water_layer import prepare_water_ring
    from .shoreline import smooth_shoreline
    water_upscale = _preview_water_upscale(document)
    # 简化距离与面积跟随采样倍数换算，保持原世界单位阈值。
    grid_scale = water_upscale / _WATER_PREVIEW_UPSCALE
    water = raster_session.water_geometry({
        "upscale": water_upscale,
        "min_area": _WATER_PREVIEW_MIN_AREA * grid_scale ** 2,
    })
    if water is None:
        rings = [[(p.x, p.z) for p in body.polygon.points]
                 for body in getattr(document.derived, "water_bodies", ())]
    else:
        rings = []
        for index in range(len(water.polygons)):
            points, pinned = prepare_water_ring(water, index, _WATER_PREVIEW_RDP * grid_scale)
            smooth = smooth_shoreline(points, pinned, _WATER_PREVIEW_CHAIKIN)
            if _poly_area(smooth) <= 1e-6:
                continue
            rings.append([
                (water.origin_x
                 + (float(x) + .5) / water.upscale * water.cell,
                 water.origin_z
                 + (float(z) + .5) / water.upscale * water.cell)
                for x, z in smooth
            ])
    for index, geometry in enumerate(_ring_geometries(rings)):
        shore = sum(hypot(b[0] - a[0], b[1] - a[1])
                    for ring in geometry['coordinates'] for a, b in zip(ring, ring[1:]))
        water_features.append(_feature(
            f"water:{index}", geometry, geometryRole="water",
            areaSquareMeters=_preview_area_square_meters(geometry),
            shorelineMeters=round(shore * METERS_PER_DEGREE)))
    return water_features


def _transit_features(session, model, options):
    from .services.transit.color import display_color, view_line_colors
    from .transit import type_def

    view_colors = view_line_colors(session.document.transit_lines, options.get("transit_color_mode", "game"))
    transit = []
    geometry_cache = {}
    transport_cfg = options["style"].get("transports", {})
    bus_geometry = {}
    options["busCorridors"] = {}
    if (transport_cfg.get("transit_view") or {}).get("composite_corridors", True):
        bus_geometry, options["busCorridors"] = session.bus_corridors(model)
    stops_by_line = {}
    for route in model.routes:
        stops_by_line[route.line_id] = max(
            stops_by_line.get(route.line_id, 0), len(route.stop_ids))
    for line in model.lines:
        kind = line.kind
        resolved = session.route_geometry(line, geometry_cache)
        parts = [part for part in resolved.parts or (resolved.points,) if len(part) >= 2]
        display_parts = bus_geometry[line.id].parts if line.id in bus_geometry else parts
        coordinates = [[world_to_geo(point.x, point.z) for point in part] for part in display_parts]
        if not coordinates:
            continue
        line_id = int(line.id)
        td = type_def(kind)
        type_cfg = transport_cfg.get("types", {}).get(td.key, {})
        color = display_color(line, model, type_cfg, td.style, view_colors)
        group = model.group_of.get(line_id)
        transit.append(_feature(
            f"route:{line_id}",
            ({"type": "LineString", "coordinates": coordinates[0]} if len(coordinates) == 1
             else {"type": "MultiLineString", "coordinates": coordinates}),
            routeId=line_id, lineId=line_id,
            groupId=group.id if group is not None else None,
            name=str(line.name or ""),
            kind=_enum_text(kind).lower(), pathKind=_enum_text(resolved.kind),
            color=color,
            stopCount=stops_by_line.get(line_id, 0),
            lengthMeters=resolved.length_m,
            geometryRole="transit-line"))
    return transit


def _station_features(model):
    stations = []
    for item in model.stations:
        serving = {int(value) for value in getattr(
            item, "serving_line_ids", ())}
        position = item.position
        if position is None:
            continue
        name_obj = getattr(item, "name", "")
        name = str(getattr(name_obj, "text", name_obj) or "").strip()
        stations.append(_feature(
            f"station:{item.id}", {"type": "Point",
                "coordinates": world_to_geo(position.x, position.z)},
            stationId=str(item.id), name=name, poiId=f"station:{item.id}",
            memberStopIds=list(item.member_stop_ids), symbolKind="station", drawName=bool(name),
            kind=_enum_text(getattr(item, "kind", "station")).lower(),
            servingLineIds=sorted(serving),
            servingGroupIds=sorted(int(value) for value in getattr(
                item, "serving_group_ids", ())),
            servingLineCount=len(serving),
            nameSource=str(getattr(name_obj, "source", "") or ""),
            priority=len(serving),
            geometryRole="station"))
    return stations


def _area_features(document, options):
    from .layers.district_layer import renderable_administrative_districts
    from .zone_geometry import district_contours, functional_zone_geometries

    def area(item, polygons, *, palette=None, **extra):
        geometry = _polygons(polygons)
        return _feature(f"area:{item.id}", geometry, areaId=item.id, **extra,
                        name=item.name.text, kind=item.kind, zoneKind=_enum_text(item.zone_kind),
                        geometryRole="area", areaSquareMeters=_preview_area_square_meters(geometry),
                        **({"paletteIndex": palette} if palette is not None else {}))

    administrative = renderable_administrative_districts(document, options.get("district_ids"))
    park_ids = options.get("park_ids")
    functional = [item for item in document.park_zones if park_ids is None or item.id in park_ids]
    districts, zones = [], []
    for item, polygons, source_ids in functional_zone_geometries(functional):
        coordinates = [[[world_to_geo(x, z) for x, z in ring] for ring in rings] for rings in polygons]
        zones.append(area(item, coordinates, sourceAreaIds=source_ids))

    bounds = layer_grid_bounds(document)
    grid_parks = [item for item in functional if item.grid_points or item.grid_outline]
    for items, target, cell, key in (
            (administrative, districts, document.district_cell, "district"),
            (grid_parks, zones, document.park_cell, "zone")):
        contours = district_contours(items, cell, options["style"].get(key, {}), bounds, bounds)
        for i, (item, parts) in enumerate(contours):
            polygons = []
            for rings in parts:
                polygon = []
                for ring in rings:
                    coordinates = [world_to_geo(x, z) for x, z in ring]
                    if coordinates[0] != coordinates[-1]:
                        coordinates.append(coordinates[0])
                    polygon.append(coordinates)
                polygons.append(polygon)
            # 预览保留旧文件中网格不可用时的边界。
            if not polygons and item.boundary:
                geometry = _polygon_geometry(item.boundary.points)
                if geometry:
                    polygons = [geometry["coordinates"]]
            if polygons:
                target.append(area(item, polygons, palette=i if key == "district" else None))
    return districts, zones


def _compile_pois(session, root, revision, sources, options, building_names, icons, atlas):
    cfg = options["style"].get("poi_icons", {})
    place_properties = _place_properties(session.document, building_names)
    from .services.poi.visibility import visible_pois, icon_visibility_dependencies
    from .services.poi.ownership import poi_group_for, poi_visibility_group_for
    visibility = cfg.get("visibility_snapshot")
    profile = cfg.get("active_profile", {})
    modern = isinstance(profile, dict) and bool(profile)
    params, transit_params = options["poiJobs"]

    @lru_cache(maxsize=None)
    def resolve(key):
        status = icons.icon_status(key)
        if status != "visible":
            return status, "", "#505564"
        filename = icons.get_icon(key)["file"]
        return status, filename, atlas[filename]["labelColor"]

    def poi_features(key, policy):
        transit = key == "transitViewPois"
        prefix = "transit-view-poi" if transit else "poi"
        catalog = session.poi_catalog(policy, mapping=options["mappingSnapshot"],
                                      station_fix=options["stationFix"])
        groups = {str(group.id): group for group in catalog.facility_groups}
        dependencies = icon_visibility_dependencies(catalog)
        settings = {
            "facility_hierarchy": cfg.get("facility_hierarchy", {}),
            "facility_selection": cfg.get("facility_selection", {}),
            "active_profile": cfg.get("transit_profile", profile),
        } if transit else cfg
        categories = policy.categories if not (transit or modern or isinstance(visibility, dict)) else ()
        features = []
        for item in visible_pois(catalog, settings, visibility_snapshot=visibility, include_hidden_icons=True):
            if not transit and not modern and item.priority < policy.min_priority:
                continue
            if categories and item.category not in categories:
                continue
            status, image, color = resolve(item.icon_key)
            if status == "hidden":
                continue
            name = building_names.poi(item, groups)
            group = groups.get(item.group_id)
            group_name = poi_group_for(item)
            visible_group = poi_visibility_group_for(item, group_name)
            owner = "transit" if transit or visible_group == "transit" else "building"
            independent = not transit and owner == "transit" and not item.parent_poi_id
            min_zoom = 0. if independent else max(
                8., log2(max(float(item.min_zoom), 1e-6) * 4096 / 17280 * 156543.03392804097))
            priority = int(item.priority)
            feature = _feature(
                f"{prefix}:{item.id}", {"type": "Point", "coordinates": world_to_geo(item.anchor.x, item.anchor.z)},
                poiId=str(item.id), sourceId=item.source.id, sourceKind=item.source.kind,
                category=item.category, kind=item.kind,
                servingLineIds=list(item.serving_line_ids), lineRelated=item.source.kind == "stop" or bool(item.serving_line_ids),
                poiGroup=group_name, visibilityGroup=visible_group, visibilityGroups=dependencies[str(item.id)],
                iconKey=item.icon_key, name=name.text, nameSource=name.source,
                semanticLevel=str(item.semantic_level), groupId=item.group_id, parentPoiId=item.parent_poi_id,
                areaId=item.area_id if item.area_id is not None or group is None else group.source_zone_id,
                groupMemberCount=len(group.member_building_ids) if group else 0,
                groupRootCount=len(group.root_building_ids) if group else 0,
                drawName=bool(item.draw_name or name.source == "category"),
                priority=max(1000, priority) if transit else priority,
                minZoom=min_zoom, owner=owner, iconStatus=status, iconImage=image, labelColor=color,
                geometryRole="poi", **({"transitPriority": priority} if transit else {}), **_poi_stop_members(item))
            if item.source.kind == "building":
                building = building_names.buildings[int(item.source.id)]
                props = feature["properties"]
                props.update(categoryId=building.category_id, categoryName=building.category_name,
                             categoryLocale=building.category_locale)
                props.update(place_properties(building))
                if str(building.role) == "TRANSIT_STATION":
                    props["stationBuilding"] = True
            features.append(feature)
        return features

    if "pois" in options["changed"]:
        pois = poi_features("pois", params)
        _apply_poi_density(pois, cfg)
        index = GrowthIndex.for_session(session)
        for feature in pois:
            props = feature["properties"]
            if props["owner"] == "transit":
                props["priority"] = max(1000, props["priority"])
            if index.available:
                feature["growthStart"] = index.poi_stage(props["sourceKind"], props["sourceId"])
        _write_geojson(root, "pois", pois, revision, sources)
    if "transitViewPois" in options["changed"]:
        transit_view_pois = poi_features("transitViewPois", transit_params)
        _apply_poi_density(transit_view_pois, {"active_profile": transit_params.active_profile,
                                             "merge_overrides": cfg.get("merge_overrides", {})})
        _write_geojson(root, "transitViewPois", transit_view_pois, revision, sources)


def _label_features(session):
    from .labeling.road_paths import street_chains

    document = session.document
    # 功能区名称由 POI 负责，行政区优先采用导出标签。
    background = {item.id for item in document.districts if item.is_background}
    labels, names = [], set()

    def district(key, point, text, priority, **extra):
        labels.append(_feature(f"label:{key}", {"type": "Point", "coordinates": world_to_geo(point.x, point.z)},
                               text=text, labelType="district", priority=priority, labelScope="district",
                               **extra, geometryRole="label"))
        names.add(text)

    for item in document.derived.labels:
        if (item.position.kind == "POINT" and item.position.x is not None
                and _enum_text(item.type).upper() == "DISTRICT_NAME" and item.ref_id not in background):
            district(item.id, item.position, item.text, int(item.priority), nameSource=_enum_text(item.source).lower())
    for item in document.districts:
        if (not item.is_background and item.position is not None and item.kind != "PARK_ZONE"
                and item.name.text and item.name.text not in names):
            district(f"district:{item.id}", item.position, item.name.text, 90)
    labels.extend(_street_label_features(street_chains(document)))
    return labels


def _reuse_sources(previous, root, sources, changed):
    # 只链接将复用的文件，避免复制后立即删除，也不能原地覆写硬链接。
    skip = {"manifest.json", "traffic.tmp", "forest-surface.tmp", "road-junctions.geojson"}
    skip.update(url.split("?")[0] for key, url in previous.manifest.get("sources", {}).items()
                if key in changed or key not in sources)
    if "builtArea" in changed:
        skip.add("built-area-surface.png")
    if "forest" in changed:
        skip.add("forest-surface.png")
    for path in previous.root.iterdir():
        if path.name in skip:
            continue
        try:
            os.link(path, root / path.name)
        except OSError:
            shutil.copy2(path, root / path.name)


class PreviewSceneCompiler:
    """编译不可变且完整的中央预览场景资源包。"""

    @classmethod
    def compile_roads(
        cls, session, style: Any, revision: int,
        *, visible: bool = True, visibility: dict[str, bool] | None = None,
        options: dict[str, Any] | None = None, previous: PreviewSceneBundle | None = None,
    ) -> PreviewSceneBundle:
        """将道路几何和局部上下顺序编译为预览图层数据。"""
        revision = int(revision)
        options = {**(options or {}), "style": getattr(style, "data", style)}
        phase = options.get("phase", "full")
        if phase == "base":
            data = options["style"]
            options["style"] = {**data, "roads": {**data.get("roads", {}), "accurate_intersections": False}}
        performance = options.get("performance")
        report = options.get("progress", lambda _pct, _message: None)
        check_cancel = options.get("check_cancel", lambda: None)
        check_cancel()
        _require_present_scene(options)
        document = session.document
        if (previous and previous.navigation_session and
                previous.navigation_session.document_token is not session.document_token):
            previous = None
        if "sourceMap" not in options:
            options["sourceMap"] = document.metadata.source_path
            if options["sourceMap"]:
                options.pop("sourceSignatures", None)
        show_satellite = (visibility or {}).get("satellite", False)
        if show_satellite:
            from .satellite_image import ensure_satellite
            ensure_satellite(document)
        options["satelliteReady"] = bool(show_satellite or (previous and previous.manifest["sources"].get("satellite")))
        # 这些字符串会原样出现在状态栏里 —— 只写用户看得懂的动作，
        # 不带 WebGL / 场景 / 编译 / 版本号这类内部词。
        report(12, tr("gui.progress.scene.data"))
        check_cancel()
        scene_id = session.preview_id
        root = Path(tempfile.mkdtemp(prefix="csl-preview-scene-"))
        try:
            if "sourceSignatures" not in options:
                preview_source_signatures(options["style"], options, prepare=True)
            signatures = options["sourceSignatures"]
            if phase == "base":
                # 基础阶段只改了道路精度，建筑复用提交时的身份。
                roads = _road_signature_inputs(options["style"])
                signatures = {"roads": hashlib.sha256(_json_bytes(roads)).hexdigest(),
                              "buildings": signatures["buildings"]}
            previous_manifest = previous.manifest if previous else {}
            old_signatures = previous_manifest.get("sourceSignatures", {})
            changed = {k for k, value in signatures.items() if old_signatures.get(k) != value}
            force = bool(options.get("force"))
            if performance is not None:
                performance.set_counter("preview.signature_changed_sources", len(changed))
                performance.set_counter("preview.rebuilt_sources", len(signatures) if force else len(changed))
                performance.update_metadata(preview_force_rebuild=force)
            if force:
                changed = set(signatures)
            sources = {key: url for key, url in previous_manifest.get("sources", {}).items()
                       if key not in {"landUse", "proceduralObjects"}}
            surface_fields = dict(previous_manifest.get("surfaceFields", {}))
            if previous:
                _reuse_sources(previous, root, sources, changed)
                sources.pop("roadJunctions", None)
            options["changed"] = changed
            appearance = options["style"].get("poi_icons", {}).get("appearance", "light")
            options["terrainCorners"] = previous_manifest.get("terrainCorners")
            options["surfaceFields"] = surface_fields
            if "roads" in changed:
                report(13, tr("gui.progress.scene.roads"))
                with perf_span(performance, "preview.road_scene"):
                    scene = session.road_scene()
                report(16, tr("gui.progress.scene.draw_roads"))
                with perf_span(performance, "preview.sources.roads"):
                    accurate = bool(options["style"].get("roads", {}).get("accurate_intersections", True))
                    index = GrowthIndex.for_session(session)
                    line_features, road_order = _ordered_road_features(
                        scene, session.road_order(accurate=accurate),
                        anchors=session.service_cache.get_or_compute(
                            "road_anchors", {}, lambda: road_anchors(scene)),
                        footprint_factors=pixel_sizes.footprint_factors(options['style']['roads']),
                        growth=index if index.available else None)
                check_cancel()
                options["roadOrder"] = road_order
                _write_geojson(root, "roads", line_features, revision, sources)
                del line_features
            report(26, tr("gui.progress.scene.layers"))
            with perf_span(performance, "preview.sources.domains"), ExitStack() as domain_scope:
                terrain_corners = cls._compile_domain_sources(
                    document, session, root, revision, sources, options,
                    domain_scope=domain_scope)
            check_cancel()

            report(91, tr("gui.progress.scene.write"))
            from .export_region import document_bounds
            full_bounds = list(document_bounds(document))
            world = list(options.get("bounds") or full_bounds)
            source_revision = revision * 2 + (phase == "full") if "phase" in options else revision
            old_revisions = previous_manifest.get("sourceRevisions", {})
            manifest = {
                "schemaVersion": SCHEMA_VERSION,
                "performanceDiagnostics": bool(performance and performance.enabled),
                "sceneId": scene_id,
                "revision": revision,
                "phase": phase,
                "completion": "base" if phase == "base" else "complete",
                "world": {
                    "bounds": world,
                    "geoBounds": geo_bounds(world),
                    "minZoom": overview_min_zoom(world),
                    "projection": "csl-local-v1",
                    "orientation": "screen-right=-z;screen-up=+x",
                    "worldToGeo": {"lng": "-z/111195", "lat": "x/111195"},
                    "geoToWorld": {"x": "lat*111195", "z": "-lng*111195"},
                },
                "sources": sources,
                "roadOrder": options.get("roadOrder", previous_manifest.get("roadOrder", {})),
                "busCorridors": options.get("busCorridors", previous_manifest.get("busCorridors", {})),
                "sourceSignatures": signatures,
                "sourceRevisions": {k: source_revision if k in changed else old_revisions.get(k, revision)
                                    for k in signatures},
                "terrainCorners": terrain_corners,
                "satelliteAvailable": document._satellite_info is not None,
                "satelliteSize": options.get("satelliteSize", previous_manifest.get("satelliteSize")),
                "satelliteCorners": options.get("satelliteCorners", previous_manifest.get("satelliteCorners")),
                "surfaceFields": surface_fields,
                "areaSurfaces": True,
                "poiAtlas": {"appearance": appearance, "image": f"../../poi/{appearance}/poi-sprite.png",
                             "index": f"../../poi/{appearance}/poi-sprite.json"},
                "layers": {"satellite": False, "poi_area": False, **{key: True for key in (
                    "terrain", "built_area", "forest", "water",
                    "building", "road", "railway", "traffic",
                    "transit", "district", "zone", "poi",
                    "label", "watermark")}, **(visibility or {}), "road": bool(visible)},
                # 此顺序与 PNG 渲染器的标准绘制顺序一致；预览器可拆分图层，但必须保留分组顺序。
                "renderStack": list(_preview_render_stack()),
                "theme": preview_theme(style, options),
                "navigation": {"schemaVersion": 1, "url": "navigation.json"},
            }
            if document.metadata.origin.game.lower() == "cs1":
                manifest["layers"].setdefault("natural_landscape", True)
            else:
                manifest["layers"].pop("natural_landscape", None)
            from .preview_trees import has_trees
            surface_fields.pop("forest", None)
            # 林区按整图提取再裁剪。即使选区内没有树干，林缘也可能伸入选区。
            has_forest_source = session.service_cache.get_or_compute(
                "independent_trees", None, lambda: has_trees(document.trees, full_bounds))
            if has_forest_source and (world == full_bounds or has_trees(document.trees, world)):
                manifest["trees3d"] = {"url": "trees3d.json"}
            if has_forest_source and "forest" in signatures:
                surface_fields["forest"] = {
                    "url": f"forest-surface.png?revision={manifest['sourceRevisions']['forest']}",
                    "encoding": "signed-distance-rg16", "zero": 32768, "stepMeters": 1,
                    "sampling": "linear", "edgeMeters": FOREST_EDGE, "worldBounds": list(forest_grid(document).bounds),
                    "coverage": options["style"].get("forest", {}).get("coverage", DEFAULT_COVERAGE),
                }
            terrain = document.terrain
            if (terrain.height.values is not None and terrain.cell > 0
                    and min(terrain.rows, terrain.cols) >= 2):
                manifest["preview3d"] = {"url": "preview3d.json"}
            with perf_span(performance, "preview.manifest"):
                (root / "manifest.json").write_bytes(_json_bytes(manifest))
            report(94, tr("gui.progress.scene.ready"))
            return PreviewSceneBundle(root, scene_id, revision, manifest,
                                      navigation_session=session,
                                      road_intersections=bool(options["style"]["roads"].get("accurate_intersections", True)))
        except Exception:
            shutil.rmtree(root, ignore_errors=True)
            raise

    @classmethod
    def compile_full(cls, session, style: Any, revision: int,
                     *, visibility: dict[str, bool] | None = None,
                     options: dict[str, Any] | None = None, previous: PreviewSceneBundle | None = None,
                     ) -> PreviewSceneBundle:
        """完整场景的公开入口，以道路几何作为基础。"""
        layer_state = dict(visibility or {})
        return cls.compile_roads(
            session, style, revision,
            visible=layer_state.get("road", True), visibility=layer_state,
            options=options, previous=previous)

    @staticmethod
    def _compile_domain_sources(document, session, root: Path, revision: int,
                                sources: dict, options: dict[str, Any],
                                *, domain_scope: ExitStack) -> list[list[float]] | None:
        from .building_names import BuildingNames
        from .preview_terrain import raster_session_for_bounds

        changed = options["changed"]
        style = options["style"]
        terrain_corners = options.get("terrainCorners")
        if changed & {"terrain", "water"}:
            raster_session = raster_session_for_bounds(session, options.get("bounds"))
        if changed & {"buildings", "naturalLandscape", "functionalAreas", "pois", "transitViewPois"}:
            from .poi_color import POIColorResolver
            from .building_categories import building_categories
            cfg = style.get("poi_icons", {})
            names = BuildingNames(document.buildings, cfg.get("use_game_names", False))
            categories = building_categories(document)
            resolver = POIColorResolver(
                {**cfg, "_poi_mapping_override": style.get("_poi_mapping_override")},
                mapping=options["mappingSnapshot"].entries)
        model = None
        report = options.get("progress", lambda _pct, _message: None)
        performance = options.get("performance")
        labels = {
            "terrain": "地形纹理", "buildings": "建筑", "naturalLandscape": "自然景观",
            "functionalAreas": "功能片区", "builtArea": "建成区", "forest": "森林",
            "water": "平滑水域", "railway": "铁路", "transit": "公共交通", "stations": "站点",
            "traffic": "交通状态", "districts": "区划", "pois": "兴趣点", "labels": "文字标注",
        }
        active = [key for key in labels if key in changed]
        progress = {key: 28 + 64 * i / len(active) for i, key in enumerate(active)}

        def start(key):
            options.get("check_cancel", lambda: None)()
            domain_scope.close()
            report(progress.get(key, 28), tr("gui.progress.scene.draw_layer", label=labels[key]))
            domain_scope.enter_context(perf_span(performance, f"preview.sources.{key}"))

        def write(key, features):
            _write_geojson(root, key, features, revision, sources)

        if "satellite" in changed and options.get("satelliteReady"):
            from .satellite_image import compile_satellite
            options["satelliteCorners"], options["satelliteSize"] = compile_satellite(
                document, root, style,
                progress=lambda pct, message: report(28 + pct*.3, message))
            sources["satellite"] = f"satellite.png?revision={revision}"
        if "terrain" in changed:
            start("terrain")
            from .preview_terrain import PreviewTerrainCompiler
            terrain_corners = PreviewTerrainCompiler.compile(
                raster_session, style, options.get("terrain", {}), root,
                bounds=options.get("bounds"))
            if terrain_corners:
                sources["terrain"] = f"terrain.png?revision={revision}"
        if "buildings" in changed:
            start("buildings")
            write("buildings", _building_features(session, options, names, resolver))
        if "naturalLandscape" in changed and document.metadata.origin.game.lower() == "cs1":
            from .natural_landscape import is_natural_landscape

            start("naturalLandscape")
            features = []
            for item in document.buildings:
                if not is_natural_landscape(item, "cs1"):
                    continue
                points = item.footprint.points
                geometry = _polygon_geometry(points)
                if geometry is None:
                    continue
                selected_name = names.building(item)
                props = _building_properties(item, selected_name.text, categories[item.id], resolver, "cs1")
                features.append(_feature(f"landscape:{item.id}", geometry, **props,
                                         geometryRole="building"))
            write("naturalLandscape", features)
        if "functionalAreas" in changed:
            start("functionalAreas")
            coverage = area_coverage(options["style"].get("buildings", {}))
            game = document.metadata.origin.game.lower()
            write("functionalAreas", [
                _feature(f"area:{i}", _region_geometry({"outer": 0, "holes": range(1, len(rings))}, rings),
                         colorCategory=category, poiColor=_building_icon_color(b, resolver, game))
                for i, (category, rings, b) in enumerate(session.functional_areas(coverage))
            ])
        if "builtArea" in changed:
            start("builtArea")
            _compile_built_area(session, root, revision, sources, options)
        if "forest" in changed:
            start("forest")
            cells = set()
            for forest in document.forests if document.trees is None else ():
                data = forest.data
                for i in range(0, len(data) - 1, 2):
                    cells.add((int(data[i] // 64), int(data[i + 1] // 64)))
            write("forest", [_feature(
                f"forest:{x}:{z}", {"type": "Point", "coordinates": world_to_geo(x * 64 + 32, z * 64 + 32)},
                geometryRole="forest") for x, z in sorted(cells)])
        if "water" in changed:
            start("water")
            write("water", _water_features(document, raster_session))
        if "railway" in changed:
            start("railway")
            write("railway", list(_rail_features(document)))
        for key in ("transit", "stations"):
            if key in changed:
                start(key)
                if model is None:
                    model = session.transit_model(options["transitJob"], station_fix=options["stationFix"])
                write(key, _transit_features(session, model, options) if key == "transit" else _station_features(model))
        if "traffic" in changed:
            sources["traffic"] = f"traffic.geojson?revision={revision}"
        if "districts" in changed:
            start("districts")
            districts, zones = _area_features(document, options)
            write("districts", districts)
            write("zones", zones)
        if {"pois", "transitViewPois"} & changed:
            start("pois")
            _compile_pois(session, root, revision, sources, options, names, resolver.icon_map, resolver.atlas)
        if "labels" in changed:
            start("labels")
            write("labels", _label_features(session))
        return terrain_corners
