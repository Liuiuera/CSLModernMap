"""从 DocumentSession 增量编译 MapLibre 预览场景。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from contextlib import ExitStack
from functools import lru_cache
from math import cos, hypot, log2, sin
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import pixel_sizes
from .building_categories import building_categories
from .city_growth import GROWTH_LAYERS, GrowthIndex, stage_visibility, validate_stage
from .i18n import tr
from .map_extent import layer_grid_bounds
from .performance import perf_span, measured
from .preview_geojson import (
    METERS_PER_DEGREE, world_to_geo, _feature, _grid_contour_geometries,
    _growth_street_features, _json_bytes, _ordered_road_features, _polygon_geometry,
    _polygons, _preview_area_square_meters, _rail_features, _ring_geometries,
    _street_label_features, _visible_growth_features, _write_geojson,
    _line_geometry as _line_geometry, _road_chain_feature as _road_chain_feature,
    _road_chains as _road_chains, _road_surface_feature as _road_surface_feature,
    _traffic_collection as _traffic_collection, _traffic_features as _traffic_features,
)
from .preview_road_order import VERSION as ROAD_ORDER_VERSION
from .preview_server import poi_atlas_dir, PreviewSceneBundle, PreviewSceneServer as PreviewSceneServer
from .preview_theme import (
    preview_theme, road_theme as road_theme, _preview_font_assets,
    _preview_font_inputs, _transit_label_style as _transit_label_style,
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


@measured("preview.fingerprint")
def _document_fingerprint(document) -> str:
    def coords(points):
        return [[float(p.x), float(p.z)] for p in points]

    payload = {
        "schema": document.schema_version,
        "source": document.metadata.origin.source_name,
        "exported": document.metadata.exported_at,
        "nodes": len(document.nodes),
        "networks": len(document.networks),
        "lastNetwork": max((int(item.id) for item in document.networks), default=0),
        "streetNames": [[item.id, item.display_name, item.game_name] for item in document.networks],
        # 父级链接或网格改变后不能复用旧的设施预览。
        "buildings": [{
            "id": item.id,
            "parent": str(item.parent_building_id or item.parent_id or ""),
            "child": str(item.sub_building_id or ""),
            "displayName": item.display_name.to_dict(),
            "category": [item.category_id, item.category_name, item.category_locale],
            "growth": [item.growth_kind, item.growth_use],
            "height": [item.height_m, item.base_elevation_m, item.height_source],
            "children": sorted(map(int, item.child_ids)),
            "points": coords(item.footprint.points),
        } for item in document.buildings],
        "zones": [{
            "id": item.id, "kind": str(item.kind), "raw": str(item.source_raw),
            "cell": float(item.grid_cell or 0.0), "grid": coords(item.grid_points),
        } for item in document.districts if not item.is_background],
    }
    return hashlib.sha256(_json_bytes(payload)).hexdigest()[:24]


def _enum_text(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _preview_transit_selection(style: Any, options: dict[str, Any]):
    """为全部预览交通使用方解析同一线路选择。"""
    from .services.transit import TransitSelection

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
    return TransitSelection.from_mapping(types=raw_types, line_ids=raw_lines)


def _preview_station_merge(station_cfg, options):
    return {
        "merge_enabled": bool(options.get("station_merge_enabled", DEFAULT_STATION_MERGE_ENABLED)),
        "merge_range": float(options.get("station_merge_range", DEFAULT_STATION_MERGE_RANGE)),
        "merge_bus_tram": bool(station_cfg.get("merge_bus_tram", True)),
        "merge_train_metro": bool(station_cfg.get("merge_train_metro", False)),
    }


def _preview_transit_model(mapdata, style: Any, options: dict[str, Any], *, session=None):
    """构建线路、站点和 POI 共用的已筛选 CMM 模型。"""
    from .cmm import GroupingParams, StationMergeParams
    from .services.transit import build_transit_model

    data = getattr(style, "data", style) or {}
    transport_cfg = data.get("transports", {}) or {}
    station_cfg = transport_cfg.get("station", {}) or {}
    grouping_cfg = transport_cfg.get("grouping", {}) or {}
    selection = _preview_transit_selection(style, options)
    from .services.transit.color import hex_palette
    params = selection.to_job_params(
        station_merge=StationMergeParams(**_preview_station_merge(station_cfg, options)),
        grouping=GroupingParams(
            by_name=bool(grouping_cfg.get("by_name", True)),
            sequence_fallback=bool(grouping_cfg.get("sequence_fallback", True)),
            share_ratio=float(grouping_cfg.get("share_ratio", 0.0) or 0.0),
            merge_partial_overlap=bool(
                grouping_cfg.get("merge_partial_overlap", True)),
            share_corridors=bool(grouping_cfg.get("share_corridors", False)),
        ),
        auto_color="transit_color_mode" not in options and bool(transport_cfg.get("auto_color", True)),
        palette=tuple(hex_palette(transport_cfg.get("palette", ()))),
    )
    return (session.transit_model(params) if session is not None
            else build_transit_model(mapdata, params))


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


@lru_cache(maxsize=2)
def _poi_atlas_index(appearance):
    return json.loads((poi_atlas_dir(appearance) / "poi-sprite.json").read_bytes())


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


def _building_category(building) -> str:
    text = f"{getattr(building, 'service', '')} {_enum_text(getattr(building, 'role', ''))}".lower()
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
    step_meters = 1.0
    distance = np.asarray(field.data, dtype=np.float32)
    packed = np.clip(
        np.rint(distance / step_meters) + 32768.0, 0, 65535,
    ).astype(np.uint16)
    encoded = np.zeros((*packed.shape, 3), dtype=np.uint8)
    encoded[..., 0] = (packed >> 8).astype(np.uint8)
    encoded[..., 1] = (packed & 255).astype(np.uint8)
    filename = "built-area-surface.png"
    Image.fromarray(encoded, mode="RGB").save(
        root / filename, format="PNG", optimize=True)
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
        transit_types=options.get("poi_transit_types", selection.types),
        transit_line_ids=options.get("poi_transit_line_ids", selection.line_ids))
    transit_cfg = {**cfg, "active_profile": cfg.get("transit_profile", cfg.get("active_profile"))}
    transit_params = POIJobParams.from_style({**data, "poi_icons": transit_cfg}, scope="transit")
    return params, replace(transit_params,
        min_priority=0, categories=(),
        transit_types=options.get("transit_view_types"),
        transit_line_ids=options.get("transit_view_line_ids"))


_PRESENT_ONLY_SOURCES = {"builtArea", "satellite", "transit", "stations", "traffic", "districts", "zones", "proceduralObjects"}


def _built_surface(cfg):
    from .built_area import DEFAULT_EXCLUDE_SERVICES

    if str(cfg.get("backend", "surface")).lower() == "legacy" or cfg.get("include_parks"):
        return None
    return (float(cfg.get("surface_cell_meters", 8.0) or 8.0),
            tuple(cfg.get("exclude_services") or DEFAULT_EXCLUDE_SERVICES))


def preview_source_signatures(style, options, *, font_inputs=None):
    """只把几何依赖计入数据身份，绘制和可见性变化不重新编译数据。"""
    data = getattr(style, "data", style)
    from .satellite_filter import image_key
    transit_selection = _preview_transit_selection(style, options)
    built_cfg = data.get("built_area", {})
    surface = _built_surface(built_cfg)
    if surface is None:
        built = {k: v for k, v in built_cfg.items() if k not in {"color", "opacity", "enabled"}}
        built["webglChaikinMax"] = _BUILT_PREVIEW_CHAIKIN_MAX
    else:
        built = {"surfaceSchema": "surface-v1", "cellMeters": surface[0], "excludeServices": surface[1]}
    from dataclasses import replace
    params, transit_params = _preview_poi_params(data, options, transit_selection)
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
    road_geometry = {'pixelGeometryVersion': 1, 'orderVersion': ROAD_ORDER_VERSION,
                     'accurateIntersections': bool(data.get('roads', {}).get('accurate_intersections', True)),
                     'footprintFactors': sorted((f'{level}:{mode}', factor) for (level, mode), factor
                         in pixel_sizes.footprint_factors(data['roads']).items())}
    water_geometry = {"version": _WATER_PREVIEW_VERSION,
                      "upscale": _WATER_PREVIEW_UPSCALE,
                      "maxGridEdge": _WATER_PREVIEW_MAX_GRID_EDGE,
                      "rdp": _WATER_PREVIEW_RDP,
                      "chaikin": _WATER_PREVIEW_CHAIKIN,
                      "minArea": _WATER_PREVIEW_MIN_AREA}
    transport = data.get("transports") or {}
    station_cfg = transport.get("station") or {}
    selection = transit_selection.to_dict()
    satellite = options.get("satelliteReady", False)
    dependencies = {
        "satellite": [satellite, image_key(data) if satellite else None],
        "terrain": [data.get("terrain", {}), options.get("terrain", {}), options.get("bounds")],
        "roads": road_geometry,
        "builtArea": built,
        "pois": ["line-membership-v3", "search-category-v1", poi,
                 selection,
                 options.get("poi_transit_types"), options.get("poi_transit_line_ids"),
                 options.get("poi_hidden_categories"),
                 data.get("_poi_mapping_override"),
                 options.get("poi_mapping_revision", 0)],
        # 公共交通视图的图标只来自线路站点；普通地图的 POI 设置不能裁剪或使其失效。
        "transitViewPois": [
            replace(transit_params, show_decorative_pois=True).fingerprint, density_signature(transit_params),
            cfg.get("use_game_names", False),
            cfg.get("facility_selection", {}),
            cfg.get("facility_hierarchy", {}),
            "line-stop-icons-v4", "search-category-v1",
            data.get("_poi_mapping_override"),
            options.get("poi_mapping_revision", 0),
            poi_resources,
        ],
        "transit": ["bus-corridors-v3", selection, options.get("transit_color_mode"),
                    (transport.get("transit_view") or {}).get("composite_corridors", True),
                    {key: cfg.get("color") for key, cfg in transport.get("types", {}).items()},
                    transport.get("grouping", {})],
        "stations": [selection, _preview_station_merge(station_cfg, options)],
        "districts": [
            "navigation-anchor-v1",
            "district-palette-index-v1",
            "facility-union-v1",
            sorted(options.get("district_ids") or []),
            sorted(options.get("park_ids") or []),
            options.get("district_ids") is None,
            options.get("park_ids") is None,
            {key: data.get("district", {}).get(key)
             for key in ("smooth_blur", "smooth_iters", "contour_upscale")},
            {key: data.get("zone", {}).get(key)
             for key in ("smooth_blur", "smooth_iters", "contour_upscale")},
        ],
    }
    dependencies["zones"] = dependencies["districts"]
    poi_icon_colors = {key: cfg[key] for key in (*poi_resources, "icon_overrides") if key in cfg}
    poi_icon_colors["mappingOverride"] = data.get("_poi_mapping_override")
    dependencies["buildings"] = ["navigation-anchor-v1", "building-categories-v1", poi_icon_colors,
                                 options.get("poi_mapping_revision", 0), cfg.get("use_game_names", False)]
    dependencies["traffic"] = "edge-bands-v3"
    dependencies["railway"] = "physical-track-road-tram-v2"
    for key in ("forest", "proceduralObjects"):
        dependencies[key] = 1
    # labels.geojson 始终携带完整的道路 / 区划 / 区域文字。显示开关由
    # preview_theme 的轻量展示状态控制，不能让开关文字触发场景重编译。
    dependencies["labels"] = {"schema": "native-street-lines-v5-owned-names"}
    dependencies["labelFonts"] = _preview_font_inputs(data) if font_inputs is None else font_inputs
    dependencies["water"] = [water_geometry, options.get("bounds")]
    stage = options.get("growthStage", 100)
    if stage < 100:
        for key in ("roads", "buildings", "railway", "labels", "pois", "transitViewPois"):
            dependencies[key] = [dependencies[key], stage]
        for key in _PRESENT_ONLY_SOURCES:
            dependencies[key] = "city-growth-hidden"
    return {key: hashlib.sha256(_json_bytes(value)).hexdigest() for key, value in dependencies.items()}


def _building_features(session, options, building_names, color_resolver):
    document = session.document
    with perf_span(options.get("performance"), "preview.facilities.catalog"):
        catalog = session.facility_catalog()
    from .services.poi import facility_container_building_ids
    facility_container_ids = facility_container_building_ids(document)
    buildings = []
    categories = building_categories(document)
    for item in document.buildings:
        if int(item.id) in facility_container_ids:
            continue
        geometry = _polygon_geometry(item.footprint.points)
        if geometry is None:
            continue
        category = _building_category(item)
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
        resolved_color = color_resolver.building_color(item, document.metadata.origin.game.lower())
        poi_color = ("#%02X%02X%02X" % tuple(resolved_color[1])
                     if resolved_color is not None else None)
        buildings.append(_feature(
            f"building:{item.id}", geometry, buildingId=int(item.id),
            category=category, role=_enum_text(item.role), name=selected_name.text,
            nameSource=selected_name.source, categoryId=item.category_id,
            categoryName=item.category_name, categoryLocale=item.category_locale,
            colorCategory=categories[item.id],
            height_m=item.height_m, base_elevation_m=item.base_elevation_m,
            height_source=item.height_source,
            poiColor=poi_color,
            stationId=item.station_id, semanticLevel=semantic_level,
            groupId=group_id, parentPoiId=parent_poi_id,
            areaId=area_id, groupMemberCount=group_member_count,
            groupRootCount=group_root_count,
            geometryRole="building"))
    index = GrowthIndex.for_session(session)
    if index.available:
        for feature in buildings:
            feature["growthStart"] = index.buildings.get(feature["properties"]["buildingId"], 100)
    if options.get("growthStage", 100) < 100:
        buildings = _visible_growth_features(buildings, options["growthStage"])
    return buildings


def _compile_built_area(session, root, revision, sources, options):
    cfg = options["style"].get("built_area", {})
    surface = _built_surface(cfg)
    if surface:
        model = session.surface_model({
            "include_water": False, "include_districts": False,
            "cell_meters": surface[0], "exclude_services": surface[1],
        })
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
        from .layers.built_area_layer import _chaikin
        rings = built_area_outlines(
            session.document, **{key: cfg[key] for key in (
                "cell_meters", "buffer_meters", "exclude_services",
                "include_parks", "contour_upscale", "smooth_blur")
                if key in cfg})
        smooth_iters = min(
            _BUILT_PREVIEW_CHAIKIN_MAX,
            max(0, int(cfg.get("smooth_iters", 4) or 0)))
        rings = [smooth for ring in rings
                 for smooth in (_chaikin(ring, smooth_iters),)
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
    from .services.transit.geometry import resolve_route_geometry
    from .transit import type_def

    mapdata = session._legacy_view()
    view_colors = view_line_colors(session.document.transit_lines, options.get("transit_color_mode", "game"))
    transit = []
    geometry_cache = {}
    transport_cfg = options["style"].get("transports", {})
    bus_geometry = {}
    options["busCorridors"] = {}
    if (transport_cfg.get("transit_view") or {}).get("composite_corridors", True):
        from .carrier import build_bus_corridors
        layout = build_bus_corridors(session.document, model)
        bus_geometry = layout.line_geometries()
        options["busCorridors"] = layout.recovery_report()
    raw_by_id = model.source_lines
    stops_by_line = {}
    for route in model.routes:
        stops_by_line[route.line_id] = max(
            stops_by_line.get(route.line_id, 0), len(route.stop_ids))
    for line in model.lines:
        source_line = raw_by_id.get(int(line.id))
        if source_line is None:
            continue
        kind = line.kind
        resolved = resolve_route_geometry(
            mapdata, source_line, kind, cache=geometry_cache)
        parts = [part for part in resolved.parts or (resolved.points,) if len(part) >= 2]
        display_parts = bus_geometry[line.id].parts if line.id in bus_geometry else parts
        coordinates = [[world_to_geo(point.x, point.z) for point in part] for part in display_parts]
        if not coordinates:
            continue
        line_id = int(line.id)
        td = type_def(source_line.type)
        type_cfg = transport_cfg.get("types", {}).get(td.key, {})
        color = display_color(line, model, type_cfg, td.style, view_colors)
        group = model.group_of.get(line_id)
        route_length = sum(
            ((float(a.x) - float(b.x)) ** 2
             + (float(a.z) - float(b.z)) ** 2) ** .5
            for part in parts for a, b in zip(part, part[1:]))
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
            lengthMeters=route_length,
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
    from .layers.district_layer import DistrictLayer, renderable_administrative_districts
    from .layers.zone_layer import ZoneLayer
    from .zone_geometry import functional_zone_geometries

    def area(item, polygons, *, palette=None, **extra):
        geometry = _polygons(polygons)
        return _feature(f"area:{item.id}", geometry, areaId=item.id, **extra,
                        name=item.name.text, kind=item.kind, zoneKind=_enum_text(item.zone_kind),
                        geometryRole="area", areaSquareMeters=_preview_area_square_meters(geometry),
                        **({"paletteIndex": palette} if palette is not None else {}))

    administrative = renderable_administrative_districts(document, options.get("district_ids"))
    park_ids = options.get("park_ids")
    functional = [item for item in document.districts if item.kind == "PARK_ZONE"
                  and str(item.type_label or "").strip().lower() not in ("", "none", "0")
                  and (park_ids is None or item.id in park_ids)]
    districts, zones = [], []
    for item, polygons, source_ids in functional_zone_geometries(functional):
        coordinates = [[[world_to_geo(x, z) for x, z in ring] for ring in rings] for rings in polygons]
        zones.append(area(item, coordinates, sourceAreaIds=source_ids))

    bounds = layer_grid_bounds(document)
    for items, target, cell, layer, key in (
            (administrative, districts, document.district_cell, DistrictLayer(), "district"),
            (functional, zones, document.park_cell, ZoneLayer(), "zone")):
        contours = _grid_contour_geometries(items, cell, layer, options["style"].get(key, {}), bounds)
        for i, item in enumerate(items):
            if key == "zone" and not item.grid_points:
                continue
            polygons = contours.get(item.id)
            # 与 PNG 相同，仅在无法生成有效网格时使用旧边界。
            if not polygons and item.boundary:
                geometry = _polygon_geometry(item.boundary.points)
                if geometry:
                    polygons = [geometry["coordinates"]]
            if polygons:
                target.append(area(item, polygons, palette=i if key == "district" else None))
    return districts, zones


def _compile_pois(session, root, revision, sources, options, building_names, icons, atlas):
    from dataclasses import asdict
    cfg = options["style"].get("poi_icons", {})
    from .services.poi.visibility import visible_pois, icon_visibility_dependencies
    from .services.poi.ownership import poi_group_for, poi_visibility_group_for
    visibility = cfg.get("visibility_snapshot")
    profile = cfg.get("active_profile", {})
    modern = isinstance(profile, dict) and bool(profile)
    selection = _preview_transit_selection(options["style"], options)
    params, transit_params = _preview_poi_params(options["style"], options, selection)
    mapping = options["style"].get("_poi_mapping_override")

    @lru_cache(maxsize=None)
    def resolve(key):
        status = icons.icon_status(key)
        if status != "visible":
            return status, "", "#505564"
        filename = icons.get_icon(key)["file"]
        return status, filename, atlas[filename]["labelColor"]

    def poi_features(key, policy):
        diagnostics = options["poiDiagnostics"][key] = {k: set() for k in ("hidden", "empty", "missing", "orphan")}
        transit = key == "transitViewPois"
        prefix = "transit-view-poi" if transit else "poi"
        catalog = session.poi_catalog(asdict(policy), override_path=mapping)
        groups = {str(group.id): group for group in catalog.facility_groups}
        kinds = set(catalog.kinds)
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
            if status != "visible":
                diagnostics[status].add(item.icon_key)
                if status == "hidden":
                    continue
            if item.kind not in kinds:
                status = "orphan"
                diagnostics[status].add(str(item.id))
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
        if options.get("growthStage", 100) < 100:
            pois = _visible_growth_features(pois, options["growthStage"])
        _write_geojson(root, "pois", pois, revision, sources)
    if "transitViewPois" in options["changed"]:
        transit_view_pois = poi_features("transitViewPois", transit_params)
        _apply_poi_density(transit_view_pois, {"active_profile": transit_params.active_profile,
                                             "merge_overrides": cfg.get("merge_overrides", {})})
        _write_geojson(root, "transitViewPois", transit_view_pois, revision, sources)


def _label_features(session, stage):
    from .labeling.road_paths import street_chains
    if stage < 100:
        return _visible_growth_features(_growth_street_features(session), stage)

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
    roads = {item.id for item in document.networks if item.is_road}
    labels.extend(_street_label_features(street_chains(session._legacy_view(), road_ids=roads)))
    return labels


def _object_features(document):
    objects = []
    for item in document.procedural_objects:
        angle = float(item.rotation_y)
        c, s = cos(angle), sin(angle)
        cx, cz = item.center_x, item.center_z
        ex, ez = item.extent_x, item.extent_z
        ring = []
        for dx, dz in ((-ex, -ez), (ex, -ez), (ex, ez), (-ex, ez), (-ex, -ez)):
            x = cx + dx*c + dz*s
            z = cz - dx*s + dz*c
            ring.append(world_to_geo(x, z))
        objects.append(_feature(
            f"po:{item.id}", {"type": "Polygon", "coordinates": [ring]},
            objectId=int(item.id), name=item.prefab_name,
            geometryRole="procedural-object"))
    return objects


def _reuse_sources(previous, root, sources, changed):
    # 只链接将复用的文件，避免复制后立即删除，也不能原地覆写硬链接。
    skip = {"manifest.json", "traffic.tmp", "road-junctions.geojson", "landUse.geojson"}
    skip.update(sources[key].split("?")[0] for key in changed if key in sources)
    if "builtArea" in changed:
        skip.add("built-area-surface.png")
    for path in previous.root.iterdir():
        if path.name in skip or ("labelFonts" in changed and path.name.startswith("label-font-")):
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
        started = time.perf_counter()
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
        stage = validate_stage(options.get("growthStage", 100))
        index = GrowthIndex.for_session(session)
        growth = index if index.available else None
        if stage < 100:
            if not growth:
                raise ValueError("This document has no CS1 construction order")
            visibility = stage_visibility(visibility or {}, stage)
        document = session.document
        show_satellite = (visibility or {}).get("satellite", False)
        if show_satellite:
            from .satellite_image import ensure_satellite
            ensure_satellite(document)
        options["satelliteReady"] = stage == 100 and bool(show_satellite
                                         or (previous and previous.manifest["sources"].get("satellite")))
        # 这些字符串会原样出现在状态栏里 —— 只写用户看得懂的动作，
        # 不带 WebGL / 场景 / 编译 / 版本号这类内部词。
        report(3, tr("gui.progress.scene.roads"))
        with perf_span(performance, "preview.road_scene"):
            scene = session.road_scene()
        report(12, tr("gui.progress.scene.data"))
        with perf_span(performance, "preview.identity"):
            fingerprint = session.service_cache.get_or_compute("preview_identity", {}, lambda: _document_fingerprint(session.document))
        check_cancel()
        scene_id = f"{fingerprint}-{id(session):x}"
        root = Path(tempfile.mkdtemp(prefix="csl-preview-scene-"))
        try:
            font_inputs = _preview_font_inputs(options["style"])
            signatures = preview_source_signatures(options["style"], options, font_inputs=font_inputs)
            if phase == "base":
                signatures = {key: value for key, value in signatures.items() if key in {"roads", "buildings"}}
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
            sources = dict(previous_manifest.get("sources", {}))
            surface_fields = dict(previous_manifest.get("surfaceFields", {}))
            if previous:
                _reuse_sources(previous, root, sources, changed)
                sources.pop("roadJunctions", None)
                sources.pop("landUse", None)
            options["changed"] = changed
            diagnostics = options["poiDiagnostics"] = dict(previous.poi_diagnostics) if previous else {}
            appearance = options["style"].get("poi_icons", {}).get("appearance", "light")
            options["terrainCorners"] = previous_manifest.get("terrainCorners")
            options["surfaceFields"] = surface_fields
            if stage < 100:
                for key in _PRESENT_ONLY_SOURCES:
                    sources.pop(key, None)
                surface_fields.pop("builtArea", None)
                options["changed"] = changed - _PRESENT_ONLY_SOURCES
            if "roads" in changed:
                report(16, tr("gui.progress.scene.draw_roads"))
                with perf_span(performance, "preview.sources.roads"):
                    accurate = bool(options["style"].get("roads", {}).get("accurate_intersections", True))
                    line_features, road_order = _ordered_road_features(
                        scene, session.road_order(accurate=accurate),
                        footprint_factors=pixel_sizes.footprint_factors(options['style']['roads']), growth=growth)
                check_cancel()
                options["roadOrder"] = road_order

                if stage < 100:
                    line_features = _visible_growth_features(line_features, stage)
                _write_geojson(root, "roads", line_features, revision, sources)
            report(26, tr("gui.progress.scene.layers"))
            with perf_span(performance, "preview.sources.domains"), ExitStack() as domain_scope:
                terrain_corners = cls._compile_domain_sources(
                    document, session, root, revision, sources, options,
                    domain_scope=domain_scope)
            check_cancel()

            fonts = previous_manifest.get("fonts", {})
            if "labelFonts" in changed:
                fonts = _preview_font_assets(root, font_inputs)
            report(91, tr("gui.progress.scene.write"))
            from .export_region import document_bounds
            wx0, wz0, wx1, wz1 = options.get("bounds") or document_bounds(document)
            source_revision = revision * 2 + (phase == "full") if "phase" in options else revision
            old_revisions = previous_manifest.get("sourceRevisions", {})
            manifest = {
                "schemaVersion": SCHEMA_VERSION,
                "performanceDiagnostics": bool(performance and performance.enabled),
                "sceneId": scene_id,
                "growthStage": stage,
                **({"growthLayers": sorted(GROWTH_LAYERS)} if stage < 100 else {}),
                "revision": revision,
                "phase": phase,
                "completion": "base" if phase == "base" else "complete",
                "compileSeconds": time.perf_counter()-started,
                "documentFingerprint": fingerprint,
                "world": {
                    "bounds": [wx0, wz0, wx1, wz1],
                    "geoBounds": [[-wz1 / METERS_PER_DEGREE, wx0 / METERS_PER_DEGREE],
                                  [-wz0 / METERS_PER_DEGREE, wx1 / METERS_PER_DEGREE]],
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
                "poiIconDiagnostics": {
                    key: sorted(set().union(*(d[key] for d in diagnostics.values())))
                    for key in ("hidden", "empty", "missing", "orphan") if diagnostics
                },
                "layers": {"satellite": False, **{key: True for key in (
                    "terrain", "built_area", "poi_area", "land_use", "water",
                    "building", "road", "railway", "traffic",
                    "procedural_objects", "transit", "district", "zone", "poi",
                    "label", "watermark")}, **(visibility or {}), "road": bool(visible)},
                # 此顺序与 PNG 渲染器的标准绘制顺序一致；预览器可拆分图层，但必须保留分组顺序。
                "renderStack": list(_preview_render_stack()),
                "theme": preview_theme(style, options),
                "fonts": fonts,
                "navigation": {"schemaVersion": 1, "url": "navigation.json"},
            }
            with perf_span(performance, "preview.manifest"):
                (root / "manifest.json").write_bytes(_json_bytes(manifest))
            report(94, tr("gui.progress.scene.ready"))
            return PreviewSceneBundle(root, scene_id, revision, manifest,
                                      navigation_session=session, poi_diagnostics=diagnostics)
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
        stage = options.get("growthStage", 100)
        terrain_corners = options.get("terrainCorners")
        if changed & {"terrain", "water"}:
            raster_session = raster_session_for_bounds(session, options.get("bounds"))
        if changed & {"buildings", "pois", "transitViewPois"}:
            from .poi_color import POIColorResolver
            cfg = style.get("poi_icons", {})
            names = BuildingNames(document.buildings, cfg.get("use_game_names", False))
            atlas = _poi_atlas_index(cfg.get("appearance", "light"))
            resolver = POIColorResolver(
                {**cfg, "_poi_mapping_override": style.get("_poi_mapping_override")},
                colors={key: tuple(entry["color"]) for key, entry in atlas.items()})
        model = None
        report = options.get("progress", lambda _pct, _message: None)
        performance = options.get("performance")
        labels = {
            "terrain": "地形纹理", "buildings": "建筑与用地", "builtArea": "建成区", "forest": "森林",
            "water": "平滑水域", "railway": "铁路", "transit": "公共交通", "stations": "站点",
            "traffic": "交通状态", "districts": "区划", "pois": "兴趣点", "labels": "文字标注",
            "proceduralObjects": "程序化物体",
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
        if "builtArea" in changed:
            start("builtArea")
            _compile_built_area(session, root, revision, sources, options)
        if "forest" in changed:
            start("forest")
            cells = set()
            for forest in document.forests:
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
            stages = GrowthIndex.for_session(session).segments if stage < 100 else None
            tracks = _rail_features(document, stages)
            write("railway", _visible_growth_features(tracks, stage) if stage < 100 else list(tracks))
        for key in ("transit", "stations"):
            if key in changed:
                start(key)
                if model is None:
                    model = _preview_transit_model(session._legacy_view(), style, options, session=session)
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
            _compile_pois(session, root, revision, sources, options, names, resolver.icon_map, atlas)
        if "labels" in changed:
            start("labels")
            write("labels", _label_features(session, stage))
        if "proceduralObjects" in changed:
            start("proceduralObjects")
            write("proceduralObjects", _object_features(document))
        return terrain_corners
