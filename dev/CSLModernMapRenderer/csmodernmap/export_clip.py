"""裁剪内嵌预览场景而不修改已发布的预览资源。"""
from __future__ import annotations

import base64
import copy
import io
import json
import logging
import math
from urllib.parse import urlsplit

import numpy as np
from PIL import Image
from pathlib import Path
from shapely.ops import unary_union
from shapely import make_valid
from shapely.geometry import LineString, Point, box, mapping, shape

from .export_region import clip_bounds, normalize_bounds
from .preview_geojson import geo_bounds


def _name(url):
    return urlsplit(url).path.rsplit("/", 1)[-1]


def _decode_uri(uri):
    return io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))


def _uri(image):
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def _crop_image(source, fractions, encoding=None):
    with Image.open(source) as raw:
        image = raw.convert("RGB")
    w, h = image.size
    a, b, c, d = fractions
    extent = (a*w, b*h, c*w, d*h)
    size = (max(1, math.ceil((c-a)*w)), max(1, math.ceil((d-b)*h)))
    if encoding == "distance":
        rgb = np.asarray(image).astype(np.uint16)
        scalar = (rgb[..., 0]*256 + rgb[..., 1]).astype(np.float32)
        sampled = Image.fromarray(scalar).transform(
            size, Image.Transform.EXTENT, extent, Image.Resampling.BILINEAR)
        from .preview_terrain import encode_rg16
        result = encode_rg16(np.rint(np.asarray(sampled)))
    else:
        result = image.transform(size, Image.Transform.EXTENT, extent, Image.Resampling.BILINEAR)
    return _uri(result), result.size


def _clip_embedded_3d(source, bounds):
    from .cmm import Grid, Terrain
    from .preview_terrain import preview_3d_grid

    data = json.loads(source) if isinstance(source, str) else source
    grid = data["terrain"]
    fields = {k: grid[k] for k in ("cols", "rows", "origin", "cell")}
    heights = np.frombuffer(base64.b64decode(grid["heights"]), dtype="<f4").reshape(grid["rows"], grid["cols"])
    terrain = Terrain(**fields, height=Grid(**fields, _values=heights))
    data["terrain"] = preview_3d_grid(terrain, bounds)

    data["bridges"] = clip_bridges(data["bridges"], bounds)
    return json.dumps(data, separators=(",", ":"), allow_nan=False)


def clip_bridges(originals, bounds):
    # 在 XZ 平面裁剪，第三坐标随交点插值。切点独立成端，不能与原路口共用桥墩。
    region = box(*bounds)
    bridges = []
    cut_decks = set()
    cut_node = min((min(b["start"], b["end"]) for b in originals), default=0)
    for bridge in originals:
        line = LineString((x, z, y) for x, y, z in bridge["points"])
        inside = region.covers(line)
        if deck := bridge.get("deck"):
            if not inside or any(x < bounds[0] or x > bounds[2] or z < bounds[1] or z > bounds[3]
                                 for x, z in deck["ring"]):
                cut_decks.add(deck["group"])
        if inside:
            bridges.append(bridge)
            continue
        pieces = line.intersection(region)
        for part in getattr(pieces, "geoms", [pieces]):
            if part.geom_type != "LineString" or part.is_empty:
                continue
            first = line.project(Point(part.coords[0]))
            last = first + part.length
            clipped = dict(bridge, points=[[x, y, z] for x, z, y in part.coords])
            if first > 1e-7:
                cut_node -= 1
                clipped.update(start=cut_node, groundStart=False)
            if last < line.length - 1e-7:
                cut_node -= 1
                clipped.update(end=cut_node, groundEnd=False)
            if "pierExclusions" in bridge:
                clipped["pierExclusions"] = [[max(a, first)-first, min(b, last)-first]
                                             for a, b in bridge["pierExclusions"] if a < last and b > first]
            bridges.append(clipped)
    # 同组后面的桥也可能被裁断，收齐组号后再移除不完整的桥面，保留源数据。
    if cut_decks:
        for i, bridge in enumerate(bridges):
            if "deck" in bridge and bridge["deck"]["group"] in cut_decks:
                bridges[i] = bridge.copy()
                del bridges[i]["deck"]
    return bridges


def clip_scene_payload(payload, bounds):
    """返回仅包含指定范围内几何与纹理的深拷贝；源坐标保持地理坐标，纹理方向不变。"""
    result = copy.deepcopy(payload)
    images = result["embedded"]["images"]
    return clip_export_payload(result, bounds, images, _decode_uri)


def clip_collection(source, geo):
    """就地裁剪独占的 GeoJSON；点在矩形上的包含关系不需要构造 GEOS 对象。"""
    if source.get("type") != "FeatureCollection":
        return
    (x0, y0), (x1, y1) = geo
    clip = box(x0, y0, x1, y1)
    kept = []
    for feature in source.get("features", []):
        if not feature.get("geometry"):
            continue
        raw = feature["geometry"]
        if raw["type"] == "Point" and len(raw["coordinates"]) == 2:
            x, y = raw["coordinates"]
            if x0 <= x <= x1 and y0 <= y <= y1:
                feature["geometry"] = {"type": "Point", "coordinates": (float(x), float(y))}
                feature.pop("bbox", None)
                kept.append(feature)
            continue
        geometry = shape(raw)
        if not geometry.is_valid:
            geometry = make_valid(geometry)
        clipped = geometry.intersection(clip)
        if clipped.is_empty:
            continue
        # 切线接触不构成线或多边形的可见部分。
        family = feature["geometry"]["type"]
        if "Polygon" in family:
            parts = [g for g in getattr(clipped, "geoms", [clipped]) if g.geom_type in {"Polygon", "MultiPolygon"}]
        elif "LineString" in family:
            parts = [g for g in getattr(clipped, "geoms", [clipped]) if g.geom_type in {"LineString", "MultiLineString"}]
        else:
            parts = [clipped]
        if not parts:
            continue
        feature["geometry"] = mapping(unary_union(parts))
        for tier, raw_lod in list(feature.get("lod", {}).items()):
            part = shape(raw_lod).intersection(clip)
            family = "Polygon" if "Polygon" in raw_lod["type"] else "LineString"
            parts = [g for g in getattr(part, "geoms", [part]) if family in g.geom_type and not g.is_empty]
            if parts:
                feature["lod"][tier] = mapping(unary_union(parts))
            else:
                del feature["lod"][tier]
        if line := feature.pop("searchLine", None):
            center = shape(line).intersection(clip)
            if not center.is_empty and center.geom_type in {"LineString", "MultiLineString"}:
                feature["searchLine"] = mapping(center)
        feature.pop("bbox", None)
        kept.append(feature)
    source["features"] = kept
    source.pop("bbox", None)


def clip_export_payload(result, bounds, originals, image_source):
    """就地裁剪导出独占的要素与描述符。共享的导航图只读，裁剪后替换。"""
    manifest = result["manifest"]
    x0, z0, x1, z1 = normalize_bounds(bounds, manifest.get("world", {}).get("bounds"))
    region = [x0, z0, x1, z1]
    geo = geo_bounds(region)
    sources = result["embedded"]["sources"]
    key_3d = manifest.get("preview3d", {}).get("url")
    trees = manifest.get("trees3d", {}).get("url")
    tree_data = sources.pop(trees, None)
    for name, source in sources.items():
        if name == key_3d:
            sources[name] = _clip_embedded_3d(source, region)
        elif not isinstance(source, Path):  # 延迟读取的文件在写入 HTML 时按同一选区裁剪。
            clip_collection(source, geo)
    if tree_data is not None:
        from .preview_trees import clip_embedded_trees
        clipped = clip_embedded_trees(tree_data, region)
        if clipped is None:
            del manifest["trees3d"]
        else:
            sources[trees] = clipped

    images = result["embedded"]["images"]
    fields = manifest.get("surfaceFields", {})
    for key, descriptor in list(fields.items()):
        bx0, bz0, bx1, bz1 = descriptor["worldBounds"]
        try:
            a, b, c, d = clip_bounds(region, descriptor["worldBounds"])
        except ValueError:
            fields.pop(key)
            if descriptor.get("url"):
                originals.pop(_name(descriptor["url"]), None)
            continue
        fractions = ((a-bx0)/(bx1-bx0), (b-bz0)/(bz1-bz0),
                     (c-bx0)/(bx1-bx0), (d-bz0)/(bz1-bz0))
        if descriptor.get("url"):
            name = _name(descriptor["url"])
            images[name], _ = _crop_image(image_source(originals.pop(name)), fractions, "distance")
        descriptor["worldBounds"] = [a, b, c, d]

    for raster_key, corner_key in (("terrain", "terrainCorners"), ("satellite", "satelliteCorners")):
        terrain = manifest.get("sources", {}).get(raster_key)
        corners = manifest.get(corner_key)
        if terrain and corners:
            lng0, lng1 = min(p[0] for p in corners), max(p[0] for p in corners)
            lat0, lat1 = min(p[1] for p in corners), max(p[1] for p in corners)
            left, right = max(lng0, geo[0][0]), min(lng1, geo[1][0])
            bottom, top = max(lat0, geo[0][1]), min(lat1, geo[1][1])
            name = _name(terrain)
            if left >= right or bottom >= top:
                manifest["sources"].pop(raster_key)
                manifest[corner_key] = None
                originals.pop(name, None)
                if raster_key == "satellite":
                    manifest["satelliteAvailable"] = False
            else:
                fractions = ((left-lng0)/(lng1-lng0), (lat1-top)/(lat1-lat0),
                             (right-lng0)/(lng1-lng0), (lat1-bottom)/(lat1-lat0))
                images[name], size = _crop_image(image_source(originals.pop(name)), fractions)
                if raster_key == "satellite":
                    # Viewer 用实际纹理尺寸检查显卡上限。
                    manifest["satelliteSize"] = list(size)
                manifest[corner_key] = [[left, top], [right, top], [right, bottom], [left, bottom]]
    manifest["world"] = {**manifest.get("world", {}), "bounds": region, "geoBounds": geo}
    manifest["initialRegion"] = region
    manifest["exportRegion"] = region
    navigation = result["embedded"]["sources"].get("navigation.json")
    if navigation is not None:
        from .services.navigation import clip_navigation
        clipped_navigation = clip_navigation(navigation, region)
        result["embedded"]["sources"]["navigation.json"] = clipped_navigation
        missing_edges = clipped_navigation["diagnostics"].get("missingClipEdges", 0)
        if missing_edges:
            manifest["navigationIncomplete"] = True
            logging.getLogger(__name__).info("Skipped %d navigation edges with missing data during HTML export", missing_edges)
    return result
