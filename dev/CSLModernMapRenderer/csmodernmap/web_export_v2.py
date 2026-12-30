"""将已编译的预览场景和本地 Viewer 打包成可离线查看的单文件 HTML。"""
from __future__ import annotations

import base64
import copy
from filecmp import cmp
import gzip
import json
from html import escape
import re
import tempfile
from pathlib import Path
from typing import Any

from . import i18n
from ._paths import resource_dir
from .export_region import output_rotation

# Vite 哈希产物文件名（index-*.js / index-*.css / maplibre-gl-csp-worker.js）
_JS_RE = re.compile(r'src="\./assets/(index-[^"]+\.js)"')
_CSS_RE = re.compile(r'href="\./assets/(index-[^"]+\.css)"')
_FEATURE_COLOR_FIELDS = {
    "buildings.geojson": ("poiColor", "outerPoiColor"),
    "functionalAreas.geojson": ("poiColor",),
    "pois.geojson": ("labelColor",),
    "transitViewPois.geojson": ("labelColor",),
}
_CHUNK_RE = re.compile(
    r'<script\s+type="application/octet-stream"\s+data-cmm-chunk="([^"]+)">([A-Za-z0-9+/=]*)</script>'
)
_SCENE_TAG_START = '<script type="application/json" id="cmm-scene">'
_BUILDING_DROP_PROPS = frozenset({
    "height_source", "groupId", "parentPoiId", "groupMemberCount", "groupRootCount", "semanticLevel",
})
_POI_DROP_PROPS = frozenset({
    "groupId", "parentPoiId", "groupMemberCount", "groupRootCount", "semanticLevel", "category", "kind",
})
_AREA_SIMPLIFY_METERS = {
    "zones.geojson": 1.2,
    "districts.geojson": 1.2,
    "functionalAreas.geojson": 0.8,
    "water.geojson": 0.8,
}


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _safe_json_script(value: Any) -> str:
    """生成合法 RFC 8259 JSON 并转义 '<'，既可安全内联于 <script type=application/json> 又可按原始字节流直读。"""
    return _json_text(value).replace("<", "\\u003c")


def _escape_script(text: str) -> str:
    """内联脚本正文转义，防止出现 </script 提前截断 HTML。"""
    return re.sub(r"</script", lambda match: "<\\/" + match.group()[2:], text, flags=re.IGNORECASE)


def _data_uri(path: Path) -> str:
    """PNG 文件 → data URI（base64，mime image/png）。"""
    return "data:image/png;base64," + base64.b64encode(
        path.read_bytes()).decode("ascii")


def _embed_poi_atlas(bundle, manifest, embedded):
    """裁剪后再收集两个视图和搜索用到的图标，保留原图集坐标。"""
    atlas = manifest.pop("poiAtlas", None)
    if not atlas:
        return
    used = set()
    for key in ("pois", "transitViewPois"):
        name = manifest["sources"].get(key, "").split("?")[0]
        for feature in embedded["sources"].get(name, {}).get("features", []):
            props = feature["properties"]
            icon = props.get("iconImage") or props.get("iconKey")
            if icon:
                used.add(icon)
    if not used:
        return

    from .preview_server import poi_atlas
    if appearance := atlas.get("appearance"):
        directory, index = poi_atlas(appearance)
    else:
        directory = bundle.root
        index = json.loads((directory / "poi-sprite.json").read_bytes())
    entries = {key: entry for key, entry in index.items() if key in used}
    if entries:
        manifest["poiAtlas"] = {"image": "poi-sprite.png", "index": "poi-sprite.json"}
        embedded["images"]["poi-sprite.png"] = _data_uri(directory / "poi-sprite.png")
        embedded["poiAtlasIndex"]["poi-sprite.json"] = entries


def _read_source(path):
    data = json.loads(path.read_bytes())
    if path.suffix == ".geojson":
        # 离线地图不带生长回放；只去除本次导出副本的历史片段。
        for feature in data.get("features", []):
            feature.pop("growthStart", None)
            feature.pop("growthParts", None)
    return data


def payload_from_preview_bundle(bundle, *, theme: dict[str, Any] | None = None,
                                visibility: dict[str, bool] | None = None,
                                region=None, rotation: Any = None, view: dict | None = None,
                                navigation_enabled=True, html_quality="standard", _defer=False) -> dict:
    """复用已发布的预览包，按范围裁剪导出副本并写入当前视图。"""
    from .output_profiles import validate_html_quality

    quality = validate_html_quality(html_quality)
    effective_layers = {**bundle.manifest.get("layers", {}), **(visibility or {})}
    if "naturalLandscape" not in bundle.manifest.get("sources", {}):
        effective_layers.pop("natural_landscape", None)
    sources: dict[str, Any] = {}
    images: dict[str, str] = {}
    # 在裁剪前只记录原始文件。裁掉的图无需读取，其余图只编码最终输出。
    rasters: dict[str, Path] = {}
    source_files = {url.split("?")[0] for url in bundle.manifest.get("sources", {}).values()}
    # 图集需要预先检查裁剪后可见的 POI。其他图层可延迟到写入时逐个载入。
    eager_files = {bundle.manifest.get("sources", {}).get(key, "").split("?")[0]
                   for key in ("pois", "transitViewPois")}
    if "traffic" in bundle.manifest.get("sources", {}):
        bundle.traffic_path()
    if "forest" in bundle.manifest.get("surfaceFields", {}):
        bundle.forest_path()
    for path in bundle.root.iterdir():
        if path.is_dir():
            continue
        name = path.name
        if name in {"manifest.json", "poi-sprite.png", "poi-sprite.json"}:
            continue
        if name.endswith(".png"):
            if name == "forest-surface.png" and "forest" not in bundle.manifest.get("surfaceFields", {}):
                continue
            if name == "satellite.png" and not effective_layers.get("satellite", False):
                continue
            rasters[name] = path
        elif name.endswith((".json", ".geojson")):
            if name.endswith(".geojson") and name not in source_files:
                continue
            lazy = _defer and name.endswith(".geojson") and name not in eager_files
            sources[name] = path if lazy else _read_source(path)

    manifest = dict(bundle.manifest)
    manifest["layers"] = effective_layers
    if not effective_layers.get("satellite", False):
        manifest["sources"] = {k: v for k, v in manifest["sources"].items() if k != "satellite"}
        manifest.pop("satelliteCorners", None)
        manifest["satelliteAvailable"] = False
    for key in ("sourceSignatures", "busCorridors", "phase", "areaSurfaces",
                "navigationRoute", "navigationRouteOmitted"):
        manifest.pop(key, None)
    if not navigation_enabled:
        manifest.pop("navigation", None)
        sources.pop("navigation.json", None)
    elif manifest.get("navigation"):
        navigation = bundle.navigation_payload()
        if navigation is not None:
            sources["navigation.json"] = navigation
    embedded = {
        "sources": sources, "images": images,
        "poiAtlasIndex": {},
    }
    payload = {"manifest": manifest, "embedded": embedded}
    if region is not None:
        from .export_clip import clip_export_payload
        manifest["sources"] = dict(manifest["sources"])
        if "surfaceFields" in manifest:
            manifest["surfaceFields"] = {key: dict(field) for key, field in manifest["surfaceFields"].items()}
        clip_export_payload(payload, region, rasters, lambda path: path)
    if "trees3d" in manifest:
        name = manifest["trees3d"]["url"]
        data = bundle.trees3d_payload(manifest["world"]["bounds"] if region is not None else None)
        if data is None:
            del manifest["trees3d"]
        else:
            sources[name] = data.decode("ascii")
    if "preview3d" in manifest:
        name = manifest["preview3d"]["url"]
        if name not in sources:
            data = bundle.preview3d_payload(manifest["world"]["bounds"] if region is not None else None)
            if data is None:
                raise RuntimeError("3D source requires a document session")
            # 复用预览缓存，进入立体地形视图时再解析桥梁和高程。
            sources[name] = data.decode("utf-8")
    images.update((name, _data_uri(path)) for name, path in rasters.items())
    _embed_poi_atlas(bundle, manifest, embedded)
    manifest["htmlQuality"] = quality
    if theme is not None:
        manifest["theme"] = theme
    manifest["rotation"] = output_rotation(str(rotation) if rotation is not None else 0)
    if view is not None:
        manifest["view"] = copy.deepcopy(view)
    return payload


class ViewerAssetsError(RuntimeError):
    """离线网页所需的 Viewer 文件缺失或不可读。"""


def viewer_assets(viewer_dist: Path) -> tuple[str, tuple[Path, Path, Path, Path]]:
    index = viewer_dist / "index.html"
    try:
        text = index.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ViewerAssetsError(i18n.tr('ui.web_export_v2._viewer_assets.1669cd8574', p0=index)) from exc
    js_match, css_match = _JS_RE.search(text), _CSS_RE.search(text)
    if not js_match or not css_match:
        raise ViewerAssetsError(i18n.tr('ui.web_export_v2._viewer_assets.28040ea0ef', p0=index))
    assets = viewer_dist / "assets"
    paths = (assets / js_match.group(1), assets / css_match.group(1),
             assets / "maplibre-gl-csp-worker.js", viewer_dist / "preview-errors.js")
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise ViewerAssetsError(i18n.tr('ui.web_export_v2._viewer_assets.3c4c241c6f', p0=missing))
    return text, paths


def _round_coords(coords: Any, digits: int = 7) -> Any:
    if not isinstance(coords, (list, tuple)):
        return coords
    if coords and isinstance(coords[0], (int, float)):
        return [round(float(v), digits) for v in coords]
    rounded = [_round_coords(item, digits) for item in coords]
    # 保持闭合多边形环的有效顶点数，避免极小环退化。
    if (len(coords) >= 4 and isinstance(coords[0], (list, tuple))
            and coords[0] and isinstance(coords[0][0], (int, float))
            and coords[0] == coords[-1]):
        dedup = [rounded[0]]
        for pt in rounded[1:]:
            if pt != dedup[-1]:
                dedup.append(pt)
        if dedup[0] != dedup[-1]:
            dedup.append(dedup[0])
        if len(dedup) < 4:
            return coords
        return dedup
    return rounded


def _count_geom_vertices(geom: dict | None) -> int:
    if not geom:
        return 0
    coords = geom.get("coordinates")
    gtype = geom.get("type")
    if gtype == "Point":
        return 1 if coords else 0
    if gtype in ("LineString", "MultiPoint"):
        return len(coords or ())
    if gtype in ("Polygon", "MultiLineString"):
        return sum(len(ring) for ring in (coords or ()))
    if gtype == "MultiPolygon":
        return sum(len(ring) for poly in (coords or ()) for ring in poly)
    return 0


def _slim_properties(name: str, props: dict[str, Any]) -> dict[str, Any]:
    if name == "buildings.geojson":
        out = {}
        for k, v in props.items():
            if k in _BUILDING_DROP_PROPS:
                continue
            if v is None or v == "":
                continue
            if k == "navigationAnchor" and isinstance(v, list):
                v = [round(float(x), 7) for x in v]
            out[k] = v
        return out
    if name in ("pois.geojson", "transitViewPois.geojson"):
        has_icon_image = bool(props.get("iconImage"))
        keep_lines = bool(props.get("lineRelated")) or bool(props.get("servingLineIds"))
        out = {}
        for k, v in props.items():
            if k in _POI_DROP_PROPS:
                continue
            if k == "iconKey" and has_icon_image:
                continue
            if k in ("lineRelated", "servingLineIds") and not keep_lines:
                continue
            if v is None or v == "":
                continue
            out[k] = v
        return out
    if "navigationAnchor" in props and isinstance(props["navigationAnchor"], list):
        out = dict(props)
        out["navigationAnchor"] = [round(float(x), 7) for x in out["navigationAnchor"]]
        return out
    return props


def _slim_export_geojson(name: str, source: Any) -> Any:
    """仅在离线导出写出前对非道路 GeoJSON 做保拓扑多边形抽稀、厘米级坐标舍入与无用属性裁剪。"""
    if (name == "roads.geojson" or not isinstance(source, dict)
            or source.get("type") != "FeatureCollection" or "features" not in source):
        return source
    features = source["features"]
    if not features:
        return source

    geometries = [f.get("geometry") for f in features]
    tol_m = _AREA_SIMPLIFY_METERS.get(name)
    if tol_m is not None and sum(_count_geom_vertices(g) for g in geometries) > 4000:
        import shapely
        from shapely.geometry import mapping, shape
        from .preview_geojson import METERS_PER_DEGREE

        tol_deg = tol_m / METERS_PER_DEGREE
        shapes = [shape(g) if g else None for g in geometries]
        valid_idx = [i for i, s in enumerate(shapes) if s is not None and not s.is_empty]
        if valid_idx:
            sub = [shapes[i] for i in valid_idx]
            simplified = None
            if name in ("zones.geojson", "districts.geojson") and hasattr(shapely, "coverage_simplify"):
                try:
                    cand = list(shapely.coverage_simplify(sub, tol_deg))
                    if all(g is not None and not g.is_empty and g.is_valid for g in cand):
                        simplified = cand
                except Exception:
                    simplified = None
            if simplified is None:
                simplified = [g.simplify(tol_deg, preserve_topology=True) for g in sub]
            geometries = list(geometries)
            for idx, g in zip(valid_idx, simplified):
                if g is not None and not g.is_empty:
                    geometries[idx] = mapping(g)

    slimmed_features = []
    for f, geom in zip(features, geometries):
        new_f = dict(f)
        if geom and "coordinates" in geom:
            new_f["geometry"] = {"type": geom["type"], "coordinates": _round_coords(geom["coordinates"], 7)}
        if "properties" in f and isinstance(f["properties"], dict):
            new_f["properties"] = _slim_properties(name, f["properties"])
        slimmed_features.append(new_f)
    return {**source, "features": slimmed_features}


def render_export_html(payload: dict, viewer_dist: Path, city: str = "") -> str:
    """内存和文件导出共同使用一个模板。"""
    return "".join(_html_parts(payload, viewer_dist, city))


def _export_source(source, geo, name: str = ""):
    if isinstance(source, Path):
        from .export_clip import clip_collection
        source = _read_source(source)
        if geo is not None:
            clip_collection(source, geo)
    if name:
        source = _slim_export_geojson(name, source)
    return source


def _encode_source_gzip_b64(name: str, source: Any, geo) -> str:
    source = _export_source(source, geo, name=name)
    raw = source if isinstance(source, str) else _json_text(source)
    packed = gzip.compress(raw.encode("utf-8"), compresslevel=3, mtime=0)
    return base64.b64encode(packed).decode("ascii")


def _strip_data_uri_b64(data_uri: str) -> tuple[str, str]:
    if data_uri.startswith("data:") and ";base64," in data_uri:
        header, b64 = data_uri.split(";base64,", 1)
        return header[5:], b64
    return "image/png", data_uri


def city_summary(document):
    counters = getattr(getattr(document, "metadata", None), "counters", {})
    buildings = getattr(document, "buildings", None)
    values = {"population": counters.get("population"),
              "buildings": len(buildings) if buildings else counters.get("buildings")}
    return {key: value for key, value in values.items() if type(value) is int and value >= 0}


_MAP_LOADING = {
    "en": ("Opening the map…", "Preparing the map…", "Almost done…", "Could not open the map."),
    "zh-CN": ("正在打开地图…", "正在准备地图…", "即将完成…", "无法打开地图。"),
    "zh-TW": ("正在開啟地圖…", "正在準備地圖…", "即將完成…", "無法開啟地圖。"),
    "de": ("Karte wird geöffnet…", "Karte wird vorbereitet…", "Fast fertig…", "Die Karte konnte nicht geöffnet werden."),
    "es": ("Abriendo el mapa…", "Preparando el mapa…", "Ya casi está…", "No se pudo abrir el mapa."),
    "fr": ("Ouverture de la carte…", "Préparation de la carte…", "Presque terminé…", "Impossible d’ouvrir la carte."),
    "it": ("Apertura della mappa…", "Preparazione della mappa…", "Quasi fatto…", "Impossibile aprire la mappa."),
    "ja": ("地図を開いています…", "地図を準備しています…", "まもなく完了します…", "地図を開けませんでした。"),
    "ko": ("지도를 여는 중…", "지도를 준비하는 중…", "곧 완료됩니다…", "지도를 열 수 없습니다."),
    "pl": ("Otwieranie mapy…", "Przygotowywanie mapy…", "Prawie gotowe…", "Nie udało się otworzyć mapy."),
    "pt-BR": ("Abrindo o mapa…", "Preparando o mapa…", "Quase pronto…", "Não foi possível abrir o mapa."),
    "ru": ("Открываем карту…", "Подготавливаем карту…", "Почти готово…", "Не удалось открыть карту."),
}


def _html_parts(payload, viewer_dist, city, summary=None):
    try:
        _, assets = viewer_assets(viewer_dist)
        js, css, worker, startup_errors = (p.read_text(encoding="utf-8") for p in assets)
    except (OSError, UnicodeError) as exc:
        raise ViewerAssetsError(str(exc)) from exc
    title = i18n.tr('ui.web_export_v2.render_export_html.cee2179528', p0=city) if city else i18n.tr('ui.web_export_v2.render_export_html.0fe5c970b8')
    worker_json = _escape_script(json.dumps(worker, ensure_ascii=False))
    # 旧版预览器可能早于适配后的 Vellum 标注和此提示。
    notices = []
    for label, filename in (("Vellum", "VELLUM_LICENSE.txt"), ("i18next", "I18NEXT_LICENSE.txt"),
                            ("Navigation dependencies", "NAVIGATION_LICENSES.txt")):
        path = viewer_dist / filename
        notice = path.read_text(encoding="utf-8") if path.is_file() else ""
        notices.append(f"<!-- {label}\n{notice}\n-->")
    licenses = "\n".join(notices)
    # Keep the city details in the first block so a local library can read them without loading the scene.
    details = _safe_json_script({"city": city, **(summary or {})})
    opening, preparing, finishing, failed = map(escape, _MAP_LOADING.get(i18n.LANG, _MAP_LOADING["en"]))
    manifest = payload["manifest"]
    geo = manifest["world"]["geoBounds"] if "exportRegion" in manifest else None
    embedded = payload["embedded"]
    image_mimes: dict[str, str] = {}
    image_chunks: list[tuple[str, str]] = []
    for img_name, uri in embedded["images"].items():
        mime, b64 = _strip_data_uri_b64(uri)
        image_mimes[img_name] = mime
        image_chunks.append((f"image:{img_name}", b64))

    scene_meta: dict[str, Any] = {
        "format": "cmm-chunks-v1",
        "manifest": manifest,
        "poiAtlasIndex": embedded["poiAtlasIndex"],
        "sources": list(embedded["sources"].keys()),
        "images": image_mimes,
    }
    paired = payload.get("pairedTheme")
    paired_image_chunks: list[tuple[str, str]] = []
    if paired:
        p_emb = paired["embedded"]
        p_img_mimes: dict[str, str] = {}
        for img_name, uri in p_emb["images"].items():
            mime, b64 = _strip_data_uri_b64(uri)
            p_img_mimes[img_name] = mime
            paired_image_chunks.append((f"paired-image:{img_name}", b64))
        scene_meta["pairedTheme"] = {
            "dark": paired["dark"],
            "manifest": paired["manifest"],
            "poiAtlasIndex": p_emb["poiAtlasIndex"],
            "sources": list(p_emb["sources"].keys()),
            "images": p_img_mimes,
        }

    yield f"""<!DOCTYPE html>
<html lang="{escape(i18n.LANG, quote=True)}">
<head>
<meta charset="UTF-8">
<script type="application/json" id="cmm-city">{details}</script>
{licenses}
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{escape(title)}</title>
<style>
{css}
</style>
</head>
<body>
<div id="map"></div>
<div id="selection" aria-hidden="true"></div>
<div id="status" role="status" data-loading data-load-preparing="{preparing}"
     data-load-finishing="{finishing}" data-load-failed="{failed}">{opening}</div>
<script>{_escape_script(startup_errors)}</script>
<script>window.__CSL_SCENE_WORKER_SRC__={worker_json};</script>
{_SCENE_TAG_START}{_safe_json_script(scene_meta)}</script>
"""
    for name, src in embedded["sources"].items():
        b64 = _encode_source_gzip_b64(name, src, geo)
        yield f'<script type="application/octet-stream" data-cmm-chunk="source:{escape(name, quote=True)}">{b64}</script>\n'
    for index, b64 in enumerate(payload.get("tileBlocks", ())):
        yield f'<script type="application/octet-stream" data-cmm-chunk="tile:{index}">{b64}</script>\n'
    for chunk_id, b64 in image_chunks:
        yield f'<script type="application/octet-stream" data-cmm-chunk="{escape(chunk_id, quote=True)}">{b64}</script>\n'
    if paired:
        for name, src in paired["embedded"]["sources"].items():
            b64 = _encode_source_gzip_b64(name, src, geo)
            yield f'<script type="application/octet-stream" data-cmm-chunk="paired-source:{escape(name, quote=True)}">{b64}</script>\n'
        for chunk_id, b64 in paired_image_chunks:
            yield f'<script type="application/octet-stream" data-cmm-chunk="{escape(chunk_id, quote=True)}">{b64}</script>\n'
    yield f"""<script type="module">{_escape_script(js)}</script>
</body>
</html>
"""


def read_export_html(html: str | bytes) -> dict[str, Any]:
    """从分块离线 HTML 中还原逻辑场景结构（供测试与诊断工具校验）。"""
    text = html if isinstance(html, str) else bytes(html).decode("utf-8")
    start = text.find(_SCENE_TAG_START)
    if start < 0:
        marker = "<script>window.__CSL_SCENE__="
        start = text.find(marker)
        end = text.find(";</script>", start + len(marker))
        if start < 0 or end < 0:
            raise ValueError("Missing cmm-scene metadata block")
        return json.loads(text[start + len(marker):end])
    start += len(_SCENE_TAG_START)
    end = text.find("</script>", start)
    if end < 0:
        raise ValueError("Unterminated cmm-scene metadata block")
    meta = json.loads(text[start:end])
    chunks = dict(_CHUNK_RE.findall(text[end:]))

    def build_embedded(info: dict[str, Any], prefix: str) -> dict[str, Any]:
        src_prefix = f"{prefix}source:"
        img_prefix = f"{prefix}image:"
        sources = {name: {"gzip": chunks[src_prefix + name]} for name in info.get("sources", ())}
        images = {
            name: f"data:{mime};base64,{chunks[img_prefix + name]}"
            for name, mime in info.get("images", {}).items()
        }
        return {
            "sources": sources,
            "images": images,
            "poiAtlasIndex": info.get("poiAtlasIndex", {}),
        }

    result: dict[str, Any] = {
        "manifest": meta["manifest"],
        "embedded": build_embedded(meta, ""),
    }
    if "pairedTheme" in meta:
        p_meta = meta["pairedTheme"]
        result["pairedTheme"] = {
            "dark": p_meta["dark"],
            "manifest": p_meta["manifest"],
            "embedded": build_embedded(p_meta, "paired-"),
        }
    return result


def _same_resource(first, second):
    if isinstance(first, Path) and isinstance(second, Path):
        return first.samefile(second) or cmp(first, second, shallow=False)
    return first == second


def _feature_color_override(shared, alternate, fields, geo, name: str = ""):
    if isinstance(fields, str):
        fields = (fields,)
    shared = _export_source(shared, geo, name=name)
    alternate = _export_source(alternate, geo, name=name)
    base_features = shared["features"]
    other_features = alternate["features"]
    if len(base_features) != len(other_features):
        return alternate
    if {k: v for k, v in shared.items() if k != "features"} != {
            k: v for k, v in alternate.items() if k != "features"}:
        return alternate
    field_set = set(fields)
    for base, other in zip(base_features, other_features):
        if {k: v for k, v in base.items() if k != "properties"} != {
                k: v for k, v in other.items() if k != "properties"}:
            return alternate
        base_props, other_props = base["properties"], other["properties"]
        if (base_props.keys() - field_set) != (other_props.keys() - field_set):
            return alternate
        if any(base_props[k] != other_props[k] for k in (base_props.keys() - field_set)):
            return alternate
    changed_fields = [
        f for f in fields
        if any(b["properties"].get(f) != o["properties"].get(f)
               for b, o in zip(base_features, other_features))
    ]
    if not changed_fields:
        return None
    if len(changed_fields) == 1:
        field = changed_fields[0]
        return {"featureColorField": field, "colors": [o["properties"].get(field) for o in other_features]}
    return {
        "featureColorFields": {
            field: [o["properties"].get(field) for o in other_features]
            for field in changed_fields
        }
    }


def _add_paired_theme(payload, alternate, dark):
    manifest = payload["manifest"]
    geo = manifest["world"]["geoBounds"] if "exportRegion" in manifest else None
    alternate["manifest"]["sceneId"] = manifest["sceneId"]
    for section, resources in alternate["embedded"].items():
        shared = payload["embedded"][section]
        differences = {}
        for name, data in resources.items():
            if name in shared:
                if _same_resource(data, shared[name]):
                    continue
                if section == "sources" and name in _FEATURE_COLOR_FIELDS:
                    data = _feature_color_override(shared[name], data, _FEATURE_COLOR_FIELDS[name], geo, name=name)
                    if data is None:
                        continue
            differences[name] = data
        alternate["embedded"][section] = differences
    payload["pairedTheme"] = {"dark": dark, **alternate}


def export_preview_bundle(bundle, city: str, out_path, *, summary=None,
                          theme: dict[str, Any] | None = None,
                          visibility: dict[str, bool] | None = None,
                          region=None, rotation: Any = None, view: dict | None = None,
                          navigation_enabled=True, html_quality="standard", alternative=None,
                          check_cancel=lambda: None) -> str:
    """将编译好的场景保存为独立 HTML。"""
    options = dict(visibility=visibility, region=region,
        rotation=rotation, view=view, navigation_enabled=navigation_enabled, html_quality=html_quality,
        _defer=True)
    payload = payload_from_preview_bundle(bundle, theme=theme, **options)
    if alternative is not None:
        check_cancel()
        other, variant_theme, dark = alternative
        if other is bundle:
            variant = {"manifest": dict(payload["manifest"], theme=variant_theme),
                       "embedded": {section: {} for section in payload["embedded"]}}
        else:
            variant = payload_from_preview_bundle(other, theme=variant_theme, **options)
        _add_paired_theme(payload, variant, dark)
    if payload["manifest"]["htmlQuality"] == "smooth":
        from .web_tiles import prepare_tiles

        payload["tileBlocks"] = prepare_tiles(payload, bundle, alternative[0] if alternative else None,
                                              _export_source, check_cancel)
    viewer_dist = resource_dir("viewer") / "dist"
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=out.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            for part in _html_parts(payload, viewer_dist, city, summary):
                check_cancel()
                stream.write(part)
        temporary.replace(out)
    finally:
        temporary.unlink(missing_ok=True)
    return str(out)
