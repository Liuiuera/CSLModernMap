"""裁剪内嵌预览场景而不修改已发布的预览资源。"""
from __future__ import annotations

import base64
import copy
import io
import logging
import math
from urllib.parse import urlsplit

import numpy as np
from PIL import Image
from pathlib import Path
from shapely.ops import unary_union
from shapely import make_valid
from shapely.geometry import box, mapping, shape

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
    for source in result["embedded"]["sources"].values():
        if not isinstance(source, Path):  # 延迟读取的文件在写入 HTML 时按同一选区裁剪。
            clip_collection(source, geo)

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
