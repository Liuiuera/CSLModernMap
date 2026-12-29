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
_FEATURE_COLOR_FIELDS = {"buildings.geojson": "poiColor", "pois.geojson": "labelColor",
                         "transitViewPois.geojson": "labelColor"}


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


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
    road_detail = False
    if quality == "smooth":
        from .export_region import document_bounds, normalize_bounds

        eager_files.add("buildings.geojson")
        if navigation_enabled and bundle.manifest.get("navigation"):
            # The CLI passes explicit bounds even for an entire city.
            session = bundle.navigation_session
            road_detail = region is None or (
                session is not None and normalize_bounds(region) == tuple(document_bounds(session.document)))
        if road_detail:
            eager_files.update(("transit.geojson", "roads.geojson", "traffic.geojson"))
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
    if quality == "smooth":
        from .display_distance import tag_detail
        if tag_detail(sources, road_detail=road_detail):
            manifest["distanceDetail"] = True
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


def render_export_html(payload: dict, viewer_dist: Path, city: str = "") -> str:
    """内存和文件导出共同使用一个模板。"""
    return "".join(_html_parts(payload, viewer_dist, city))


def _json_parts(value, sources=(), geo=None):
    """仅在完整的 JSON 项之间切分，保留字典顺序和数字精度。"""
    is_source_table = any(value is table for table in sources)
    if isinstance(value, list) and len(value) > 512:
        yield "["
        for start in range(0, len(value), 512):
            if start:
                yield ","
            yield _json_text(value[start:start+512])[1:-1]
        yield "]"
    elif isinstance(value, dict) and (is_source_table or (
            len(value) <= 64 and all(isinstance(k, str) for k in value))):
        yield "{"
        for i, (key, item) in enumerate(value.items()):
            if i:
                yield ","
            yield _json_text(key) + ":"
            if is_source_table:
                yield from _source_parts(key, item, geo)
            else:
                yield from _json_parts(item, sources, geo)
        yield "}"
    else:
        yield _json_text(value)


def _export_source(source, geo):
    if isinstance(source, Path):
        from .export_clip import clip_collection
        source = _read_source(source)
        if geo is not None:
            clip_collection(source, geo)
    return source


def _source_parts(name, source, geo):
    source = _export_source(source, geo)
    # Compress each source independently. The viewer opens optional layers on demand.
    raw = source if isinstance(source, str) else _json_text(source)
    packed = gzip.compress(raw.encode("utf-8"), compresslevel=3, mtime=0)
    yield '{"gzip":"' + base64.b64encode(packed).decode("ascii") + '"}'


def city_summary(document):
    counters = getattr(getattr(document, "metadata", None), "counters", {})
    buildings = getattr(document, "buildings", None)
    values = {"population": counters.get("population"),
              "buildings": len(buildings) if buildings else counters.get("buildings")}
    return {key: value for key, value in values.items() if type(value) is int and value >= 0}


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
    details = _json_text({"city": city, **(summary or {})}).replace("<", "\\u003c")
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
<div id="status" hidden></div>
<script>{_escape_script(startup_errors)}</script>
<script>window.__CSL_SCENE_WORKER_SRC__={worker_json};</script>
<script>window.__CSL_SCENE__="""
    manifest = payload["manifest"]
    geo = manifest["world"]["geoBounds"] if "exportRegion" in manifest else None
    sources = (payload["embedded"]["sources"],)
    if paired := payload.get("pairedTheme"):
        sources += (paired["embedded"]["sources"],)
    for part in _json_parts(payload, sources, geo):
        yield _escape_script(part)
    yield f""";</script>
<script type="module">{_escape_script(js)}</script>
</body>
</html>
"""


def _same_resource(first, second):
    if isinstance(first, Path) and isinstance(second, Path):
        return first.samefile(second) or cmp(first, second, shallow=False)
    return first == second


def _feature_color_override(shared, alternate, field, geo):
    shared = _export_source(shared, geo)
    alternate = _export_source(alternate, geo)
    base_features = shared["features"]
    other_features = alternate["features"]
    if len(base_features) != len(other_features):
        return alternate
    if {k: v for k, v in shared.items() if k != "features"} != {
            k: v for k, v in alternate.items() if k != "features"}:
        return alternate
    colors = []
    for base, other in zip(base_features, other_features):
        if {k: v for k, v in base.items() if k != "properties"} != {
                k: v for k, v in other.items() if k != "properties"}:
            return alternate
        base_props, other_props = base["properties"], other["properties"]
        if base_props.keys() != other_props.keys() or any(
                value != other_props[k] for k, value in base_props.items() if k != field):
            return alternate
        colors.append(other_props.get(field))
    return {"featureColorField": field, "colors": colors}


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
                    data = _feature_color_override(shared[name], data, _FEATURE_COLOR_FIELDS[name], geo)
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
