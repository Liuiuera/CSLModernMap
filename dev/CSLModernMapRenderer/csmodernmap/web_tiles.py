"""Prepare the shared native vector source and interaction records for HTML."""
import base64
import gzip
import math
import re

import mapbox_vector_tile
import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry import shape

from .export_clip import clip_collection
from .map_extent import MIN_OVERVIEW_ZOOM
from .map_lod import compile_road_axes

MAX_ZOOM, BUILDING_ZOOM = 16, 14
EXTENT = 8192
BLOCK_SIZE = 320_000
ROAD_PAINT = "featureId roadId rank sortKey flatGroup styleKey sourceStyleKey geometryRole mode level".split()
BUILDING_PAINT = ("featureId buildingId poiColor colorCategory outerPoiColor outerColorCategory "
                  "innerDepth height_m extrusionTop extrusionBase").split()
ROAD_INDEX = ("featureId roadId roadIds geometryRole styleKey sourceStyleKey rank level mode physicalWidth "
              "navigationAnchor name lengthMeters meanHeight segmentCount fragmentIndex").split()
BUILDING_INDEX = ("featureId buildingId placeBuildingId geometryRole navigationAnchor name nameSource category "
                  "categoryId categoryName categoryLocale placeName address districtName areaName role areaId "
                  "height_m height_source base_elevation_m stationId parentPoiId").split()
CATEGORIES = re.compile(
    r"metro|subway|地铁站|地鐵站|\bparks?\b|公园|公園|hospital|医院|醫院|school|学校|學校|"
    r"university|大学|大學|shopping|\bmall\b|商场|商場|airport|机场|機場|"
    r"train station|trainstation|stop:train|火车站|火車站|hotel|酒店", re.IGNORECASE)


def _fields(properties, keys):
    return {key: properties[key] for key in keys if properties.get(key) not in (None, "")}


def _mercator(x, y):
    return .5 + x / 360, .5 + np.arcsinh(np.tan(np.radians(y))) / (2 * np.pi)


class _TileLayer:
    def __init__(self, records, buffer):
        self.properties = [props for _, props in records]
        geometries = [shape(geometry) for geometry, _ in records]
        projected = shapely.transform(geometries, _mercator, interleaved=False)
        invalid = ~shapely.is_valid(projected)
        if invalid.any():
            projected[invalid] = shapely.make_valid(projected[invalid])
        self.tree = STRtree(projected)
        self.bounds = shapely.bounds(projected)
        self.buffer = buffer

    def features(self, west, south, east, north):
        pad = (east - west) * self.buffer / EXTENT
        bounds = (west - pad, south - pad, east + pad, north + pad)
        extent = shapely.box(*bounds)
        indices = np.sort(self.tree.query(extent))
        parts = self.tree.geometries[indices]
        extents = self.bounds[indices]
        crosses = ((extents[:, :2] < bounds[:2]) | (extents[:, 2:] > bounds[2:])).any(axis=1)
        parts[crosses] = shapely.intersection(parts[crosses], extent)
        scale = EXTENT / (east - west)
        parts = shapely.transform(parts, lambda xy: (xy - [west, south]) * scale)
        # Quantize after buffered clipping. Collapsed rings disappear before
        # encoding, and both neighboring tiles use the same integer grid.
        invalid = ~shapely.is_valid(parts)
        if invalid.any():
            parts[invalid] = shapely.make_valid(parts[invalid])
        parts = shapely.set_precision(parts, 1)
        parts = shapely.orient_polygons(parts, exterior_cw=True)
        return [{"geometry": piece, "properties": self.properties[index]}
                for index, part in zip(indices, parts) if not part.is_empty
                for piece in (part.geoms if part.geom_type == 'GeometryCollection' else (part,))
                if piece.geom_type in ('Polygon', 'MultiPolygon', 'LineString', 'MultiLineString')]


def _road_layer(features, tier):
    if tier == "detail":
        return _TileLayer([(f["geometry"], _fields(f["properties"], ROAD_PAINT)) for f in features], 192)
    # Middle axes use meter widths and need more padding for wide roads at tile edges.
    return _TileLayer([(f["geometry"], f["properties"]) for f in features],
                      512 if tier == "middle" else 40)


def _building_layer(features, alternate_colors):
    records = []
    for index, feature in enumerate(features):
        props = _fields(feature["properties"], BUILDING_PAINT)
        for key, alt_key in (("poiColor", "pairedPoiColor"), ("outerPoiColor", "pairedOuterPoiColor")):
            colors = alternate_colors.get(key)
            color = colors[index] if colors is not None else props.get(key)
            if color is not None:
                props[alt_key] = color
        records.append((feature["geometry"], props))
    return _TileLayer(records, 192)


def _interaction(features, roads=False):
    records = []
    for feature in features:
        props = feature["properties"]
        if props["geometryRole"] == "road-boundary":
            continue
        geometry = feature.get("searchLine")
        if geometry is None:
            if roads and feature["geometry"]["type"] in ("LineString", "MultiLineString"):
                geometry = feature["geometry"]
            else:
                geometry = {"type": "Point", "coordinates": props["navigationAnchor"]}
        records.append({"type": "Feature", "geometry": geometry,
                        "properties": _fields(props, ROAD_INDEX if roads else BUILDING_INDEX)})
    return {"type": "FeatureCollection", "features": records}


def _load_roads(source, bundle, geo, read_source):
    features = read_source(source, None)
    if not features["features"]:
        return {}
    session = bundle.navigation_session
    if session is None:
        raise ValueError("Road level of detail requires a document session")
    if geo is not None:
        clip_collection(features, geo)
    tiers = compile_road_axes(session.road_scene(), features["features"])
    if geo is not None:
        for tier, roads in tiers.items():
            collection = {"type": "FeatureCollection", "features": roads}
            clip_collection(collection, geo)
            tiers[tier] = collection["features"]
    return dict(tiers, detail=features["features"])


def _layer_kinds(features):
    kinds = {}
    for feature in features:
        props = _fields(feature["properties"], ("geometryRole", "rank", "flatGroup", "sortKey"))
        if "flatGroup" not in props:
            props.pop("sortKey", None)
        kinds[tuple(props.items())] = {"properties": props}
    return list(kinds.values())


def _category_records(buildings):
    return {"type": "FeatureCollection", "features": [
        feature for feature in buildings["features"]
        if CATEGORIES.search(" ".join(str(feature["properties"].get(key, ""))
                                      for key in ("name", "placeName", "categoryId", "categoryName")))
    ]}


def prepare_tiles(payload, bundle, alternate_bundle, read_source, check_cancel):
    manifest = payload["manifest"]
    geo = manifest["world"]["geoBounds"]
    clip = geo if "exportRegion" in manifest else None
    paired = payload.get("pairedTheme")
    layers = {}
    road_sets = {}
    min_zoom = manifest["world"].get("minZoom", MIN_OVERVIEW_ZOOM)
    metadata = {"minZoom": min_zoom, "maxZoom": MAX_ZOOM, "buildingZoom": BUILDING_ZOOM,
                "roadKinds": [], "blocks": {}, "pairedLayers": {}}
    for theme, scene in ((payload, bundle), (paired, alternate_bundle)):
        if theme is None:
            continue
        sources = theme["embedded"]["sources"]
        suffix = "" if theme is payload else "-paired"
        if "roads.geojson" in sources:
            tiers = _load_roads(sources["roads.geojson"], scene, clip, read_source)
            road_sets[suffix] = tiers
            roads = tiers.get("detail", [])
            kinds = _layer_kinds(roads)
            metadata["pairedRoadKinds" if suffix else "roadKinds"] = kinds
            sources["roads.geojson"] = _interaction(roads, roads=True)
            if suffix:
                metadata["pairedLayers"].update(roads="roads-paired", overview="overview-paired")
        source = sources.get("buildings.geojson")
        if source is None or suffix and isinstance(source, dict) and "features" not in source:
            if suffix:
                sources.pop("buildings.geojson", None)
            continue
        buildings = read_source(source, clip)["features"]
        colors = {}
        if not suffix and paired:
            override = paired["embedded"]["sources"].get("buildings.geojson")
            if isinstance(override, dict):
                if "featureColorField" in override:
                    colors = {override["featureColorField"]: override["colors"]}
                else:
                    colors = override.get("featureColorFields", {})
        layer = "buildings" + suffix
        layers[layer] = _building_layer(buildings, colors)
        metadata["pairedBuildingHeight" if suffix else "buildingHeight"] = {
            "present": bool(buildings),
            "measured": any((f["properties"].get("height_m") or 0) > 0 for f in buildings),
        }
        sources["buildings.geojson"] = _interaction(buildings)
        sources["building-categories.json"] = _category_records(sources["buildings.geojson"])
        if suffix:
            metadata["pairedLayers"]["buildings"] = layer
    if paired:
        for key in ("roads", "buildings"):
            if key not in metadata["pairedLayers"]:
                paired["manifest"]["sourceRevisions"][key] = manifest["sourceRevisions"].get(key, manifest["revision"])
    manifest["vectorTiles"] = metadata
    chunks = []
    block = bytearray()

    def flush():
        if block:
            chunks.append(base64.b64encode(block).decode("ascii"))
            block.clear()

    west, south = _mercator(*geo[0])
    east, north = _mercator(*geo[1])
    road_layers = {}
    for z in range(min_zoom, MAX_ZOOM + 1):
        tiers = (("overview",) if z < 12 else ("overview", "district") if z == 12 else
                 ("district",) if z == 13 else ("middle",) if z < 16 else ("detail",))
        road_layers = {
            tier: road_layers[tier] if tier in road_layers else {
                ("overview" if tier == "overview" else "roads") + suffix: _road_layer(roads[tier], tier)
                for suffix, roads in road_sets.items() if roads.get(tier)}
            for tier in tiers
        }
        active = {name: layer for tier in tiers for name, layer in road_layers[tier].items()}
        if z >= BUILDING_ZOOM - 1:
            active.update(layers)
        if not active:
            continue
        scale = 2 ** z
        for x in range(max(0, math.floor(west * scale) - 1), min(scale, math.floor(east * scale) + 2)):
            for y in range(max(0, math.floor((1 - north) * scale) - 1),
                           min(scale, math.floor((1 - south) * scale) + 2)):
                check_cancel()
                bounds = (x / scale, 1 - (y + 1) / scale, (x + 1) / scale, 1 - y / scale)
                features = [{"name": name, "features": records} for name, layer in active.items()
                            if (records := layer.features(*bounds))]
                if not features:
                    continue
                tile = mapbox_vector_tile.encode(features, default_options={
                    "extents": EXTENT, "check_winding_order": False,
                })
                compressed = gzip.compress(tile, compresslevel=7, mtime=0)
                if len(block) + len(compressed) > BLOCK_SIZE:
                    flush()
                metadata["blocks"][f"{z}/{x}/{y}"] = [len(chunks), len(block), len(compressed)]
                block.extend(compressed)
                block.extend(bytes(-len(compressed) % 3))
        flush()
    return chunks
