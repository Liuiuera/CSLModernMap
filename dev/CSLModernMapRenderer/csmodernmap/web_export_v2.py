"""将已编译的预览场景和本地 Viewer 打包成可离线查看的单文件 HTML。"""
from __future__ import annotations

import base64
import copy
import json
from html import escape
import re
from pathlib import Path
from typing import Any

from . import i18n
from ._paths import resource_dir
from .export_region import output_rotation

# Vite 哈希产物文件名（index-*.js / index-*.css / maplibre-gl-csp-worker.js）
_JS_RE = re.compile(r'src="\./assets/(index-[^"]+\.js)"')
_CSS_RE = re.compile(r'href="\./assets/(index-[^"]+\.css)"')


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _escape_script(text: str) -> str:
    """内联脚本正文转义，防止出现 </script 提前截断 HTML。"""
    return re.sub(r"</script", lambda match: "<\\/" + match.group()[2:], text, flags=re.IGNORECASE)


def _data_uri(path: Path) -> str:
    """PNG 文件 → data URI（base64，mime image/png）。"""
    return "data:image/png;base64," + base64.b64encode(
        path.read_bytes()).decode("ascii")


def _output_rotation(value: Any) -> int:
    """从输出选项读取顺时针旋转的四分之一圈数。"""
    if value is None:
        return 0
    try:
        return output_rotation(int(str(value).strip().rstrip("°")))
    except (TypeError, ValueError) as exc:
        raise ValueError("rotation must be 0/90/180/270") from exc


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

    from .preview_server import poi_atlas_dir
    directory = poi_atlas_dir(atlas["appearance"]) if atlas.get("appearance") else bundle.root
    index = json.loads((directory / "poi-sprite.json").read_bytes())
    entries = {key: entry for key, entry in index.items() if key in used}
    if entries:
        manifest["poiAtlas"] = {"image": "poi-sprite.png", "index": "poi-sprite.json"}
        embedded["images"]["poi-sprite.png"] = _data_uri(directory / "poi-sprite.png")
        embedded["poiAtlasIndex"]["poi-sprite.json"] = entries


def payload_from_preview_bundle(bundle, *, theme: dict[str, Any] | None = None,
                                visibility: dict[str, bool] | None = None,
                                region=None, rotation: Any = None, view: dict | None = None,
                                navigation_enabled=True, html_quality="standard") -> dict:
    """复用已发布的预览包，按范围裁剪导出副本并写入当前视图。"""
    from .output_profiles import validate_html_quality

    effective_layers = {**bundle.manifest.get("layers", {}), **(visibility or {})}
    sources: dict[str, Any] = {}
    images: dict[str, str] = {}
    # 在裁剪前只记录原始文件。裁掉的图无需读取，其余图只编码最终输出。
    rasters: dict[str, Path] = {}
    fonts: dict[str, str] = {}
    source_files = {url.split("?")[0] for url in bundle.manifest.get("sources", {}).values()}
    if "traffic" in bundle.manifest.get("sources", {}):
        bundle.traffic_path()
    for path in bundle.root.iterdir():
        if path.is_dir():
            continue
        name = path.name
        if name in {"manifest.json", "poi-sprite.png", "poi-sprite.json"}:
            continue
        if name.endswith(".png"):
            if name == "satellite.png" and not effective_layers.get("satellite", False):
                continue
            rasters[name] = path
        elif name.startswith("label-font-") and name.endswith((".ttf", ".otf")):
            fonts[name] = "data:font/" + path.suffix[1:] + ";base64," + base64.b64encode(
                path.read_bytes()).decode("ascii")
        elif name.endswith((".json", ".geojson")):
            if name.endswith(".geojson") and name not in source_files:
                continue
            data = json.loads(path.read_bytes())
            if name.endswith(".geojson"):
                # 历史分段可能跨出选区。只处理导出私有副本，桌面回放仍需原始数据。
                for feature in data.get("features", []):
                    feature.pop("growthStart", None)
                    feature.pop("growthParts", None)
            sources[name] = data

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
        "sources": sources, "images": images, "fonts": fonts,
        "poiAtlasIndex": {},
    }
    payload = {"manifest": manifest, "embedded": embedded}
    if region is not None:
        from .export_clip import clip_export_payload
        manifest["sources"] = dict(manifest["sources"])
        if "surfaceFields" in manifest:
            manifest["surfaceFields"] = {key: dict(field) for key, field in manifest["surfaceFields"].items()}
        clip_export_payload(payload, region, rasters, lambda path: path)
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
    manifest["htmlQuality"] = validate_html_quality(html_quality)
    if theme is not None:
        manifest["theme"] = theme
    manifest["rotation"] = _output_rotation(rotation)
    if view is not None:
        manifest["view"] = copy.deepcopy(view)
    return payload


class ViewerAssetsError(RuntimeError):
    """离线网页所需的 Viewer 文件缺失或不可读。"""


def viewer_assets(viewer_dist: Path) -> tuple[Path, Path, Path, Path]:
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
    return paths


def render_export_html(payload: dict, viewer_dist: Path, city: str = "") -> str:
    """把 payload 与 Viewer 组装成单文件 HTML（无 CSP meta）。"""
    try:
        js, css, worker, startup_errors = (p.read_text(encoding="utf-8") for p in viewer_assets(viewer_dist))
    except (OSError, UnicodeError) as exc:
        raise ViewerAssetsError(str(exc)) from exc
    title = i18n.tr('ui.web_export_v2.render_export_html.cee2179528', p0=city) if city else i18n.tr('ui.web_export_v2.render_export_html.0fe5c970b8')
    worker_json = _escape_script(json.dumps(worker, ensure_ascii=False))
    # 离线资源必须保留，但隐藏路况无需常驻解析后的坐标数组。
    sources = dict(payload["embedded"]["sources"])
    if "traffic.geojson" in sources and not isinstance(sources["traffic.geojson"], str):
        sources["traffic.geojson"] = _json_text(sources["traffic.geojson"])
    embedded_payload = {**payload, "embedded": {**payload["embedded"], "sources": sources}}
    payload_json = _escape_script(_json_text(embedded_payload))
    # 旧版预览器可能早于适配后的 Vellum 标注和此提示。
    notice_path = viewer_dist / "VELLUM_LICENSE.txt"
    vellum_notice = notice_path.read_text(encoding="utf-8") if notice_path.is_file() else ""
    i18next_notice_path = viewer_dist / "I18NEXT_LICENSE.txt"
    i18next_notice = i18next_notice_path.read_text(encoding="utf-8") if i18next_notice_path.is_file() else ""
    navigation_notice_path = viewer_dist / "NAVIGATION_LICENSES.txt"
    navigation_notice = navigation_notice_path.read_text(encoding="utf-8") if navigation_notice_path.is_file() else ""
    return f"""<!DOCTYPE html>
<html lang="{escape(i18n.LANG, quote=True)}">
<head>
<!-- Vellum
{vellum_notice}
-->
<!-- i18next
{i18next_notice}
-->
<!-- Navigation dependencies
{navigation_notice}
-->
<meta charset="UTF-8">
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
<script>window.__CSL_SCENE__={payload_json};</script>
<script type="module">{_escape_script(js)}</script>
</body>
</html>
"""


def export_preview_bundle(bundle, city: str, out_path, *,
                          theme: dict[str, Any] | None = None,
                          visibility: dict[str, bool] | None = None,
                          region=None, rotation: Any = None, view: dict | None = None,
                          navigation_enabled=True, html_quality="standard") -> str:
    """将当前中央预览保存为独立 HTML，不重新解析文档或编译场景。"""
    payload = payload_from_preview_bundle(
        bundle, theme=theme, visibility=visibility, region=region,
        rotation=rotation, view=view, navigation_enabled=navigation_enabled, html_quality=html_quality)
    viewer_dist = resource_dir("viewer") / "dist"
    html = render_export_html(payload, viewer_dist, city=city)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return str(out)
