"""主题编辑器的文字样图、地图预览及个人主题缩略图。"""
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
import math
import threading
import traceback
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image

from .. import theme_thumbnail
from ..fonts import font_resolution_scope, _candidate_paths, font_covers, resolve_text_font
from ..i18n import tr


_BASE = ("terrain", "water", "road")
_SCENE_LAYERS = {
    "terrain": ("terrain",),
    "water": ("terrain", "water"),
    "roads": _BASE,
    "labels": (*_BASE, "label"),
    "railway": (*_BASE, "railway"),
    "transports": (*_BASE, "railway", "metro"),
    "buildings": (*_BASE, "building"),
    "built_area": (*_BASE, "built_area", "building"),
    "zones": (*_BASE, "district", "zone"),
}


def reset_style_preview_regions(backend):
    backend._style_editor_regions.clear()


def style_editor_region(backend, scene: str):
    # 同一轮编辑保持取景不变，重新打开编辑器时再抽取。
    regions = backend._style_editor_regions
    region = regions.get(scene)
    if region is None:
        region = backend.pick_random_preview_region(scene=scene)
        regions[scene] = region
    return region


def _scene_layers(scene, registry, visibility):
    if scene == "satellite":
        yield "satellite"
        return
    keys = _SCENE_LAYERS.get(scene)
    if keys is None:
        keys = [key for key in registry if key not in ("built_area", "satellite")]
    if visibility.get("satellite"):
        from ..satellite_image import COVERING_LAYERS
        yield "satellite"
        # 总览遵循所有图层开关，专项样图只隐藏会遮挡影像的图层。
        keys = [key for key in keys if visibility.get(key) or (scene != "overall" and key not in COVERING_LAYERS)]
    yield from keys


def style_preview_render(backend, style_data: dict, size: int, scene: str = "overall"):
    from ..layers.registry import gui_layer_registry
    from ..renderer import Renderer
    from ..style import Style, strip_retired_region_palette_fields

    document, session = backend.document, backend.session
    if document is None or session is None:
        raise RuntimeError(tr("gui.error.preview_need_map"))
    style = Style(strip_retired_region_palette_fields(deepcopy(style_data)))
    style.data["_poi_mapping_override"] = str(backend.poi_mapping_override)
    renderer = Renderer(style, width=size, height=size, rotation=backend.rotation)
    if scene == "satellite" and document._satellite_info is None:
        raise ValueError(tr("gui.satellite.unavailable"))
    registry = {key: cls for key, cls, _, _ in gui_layer_registry()}
    for key in _scene_layers(scene, registry, backend.layer_visibility):
        layer = registry[key]
        if key == "water":
            renderer.add_layer(layer(upscale=1, smooth_iters=2, rdp_epsilon=6.0, min_area=250))
        else:
            renderer.add_layer(layer())
    focus = {"satellite": "buildings", "labels": "roads"}.get(scene, scene)
    return renderer.render(document, region=backend._style_editor_region(focus), final_size=size, session=session)


@dataclass
class _Job:
    epoch: int
    session: object
    identity: str
    data: dict
    render: partial


class Samples:
    def __init__(self, backend, folder, epoch, event):
        self.backend = backend
        self.folder = folder
        self.epoch = epoch
        self.event = event
        self.lock = threading.Lock()
        self.thumbnail_thread = None
        self._active = set()
        self._previews = {}
        self._thumbnails = {}
        self._closed = False

    def commands(self):
        return {"renderThemeTextSample": self.text_sample,
                "renderThemePreview": self.preview,
                "cancelThemePreview": self.cancel}

    def reset(self):
        with self.lock:
            self._previews.clear()
            self._thumbnails.clear()

    def close(self):
        with self.lock:
            self._closed = True
            self._previews.clear()
            self._thumbnails.clear()

    def cancel(self, params):
        with self.lock:
            self._previews.clear()
        return {"cancelled": True}

    def _draft(self, params):
        from .themes import validate_theme_draft
        return validate_theme_draft(params["data"], self.backend.current_style_data())

    def preview(self, params):
        request = str(params["requestId"])
        data = self._draft(params)
        scene = str(params.get("scene") or "overall")
        size = max(256, min(int(params.get("size", 640)), 1024))
        with self.lock:
            session = self.backend.session
            if session is None or self._closed:
                return {"started": False, "message": tr("ui.winui_engine.queue_theme_preview.ae3f8c8a07")}
            render = partial(self.backend.style_preview_render, data, size, scene)
            self._previews[None] = _Job(self.epoch(), session, request, data, render)
            self._start("themePreview", self._previews)
        return {"started": True}

    def thumbnail(self, identity):
        backend = self.backend
        with self.lock:
            if self._closed or identity not in backend.user_themes or backend.session is None:
                return
            data = deepcopy(backend.user_themes[identity]["data"])
            render = partial(theme_thumbnail.render, data, backend.session, dict(backend.layer_visibility),
                             backend.rotation, str(backend.poi_mapping_override))
            self._thumbnails[identity] = _Job(self.epoch(), backend.session, identity, data, render)
            self._start("themeThumbnail", self._thumbnails)

    def _prune(self, identity, keep=None):
        directory = self.backend._settings_dir / "theme-previews"
        for path in directory.glob(theme_thumbnail.cache_prefix(identity) + "*.png"):
            if path != keep:
                path.unlink()

    def forget(self, identity):
        """调用方持锁删除主题，防止旧任务在删除后重新发布。"""
        self._thumbnails.pop(identity, None)
        try:
            self._prune(identity)
        except OSError as error:
            self.event("themeThumbnailFailed", {"theme": identity, "message": str(error)})

    def _start(self, kind, pending):
        if kind in self._active:
            return
        thread = threading.Thread(target=self._run, args=(kind, pending), name=kind, daemon=True)
        if kind == "themeThumbnail":
            self.thumbnail_thread = thread
        self._active.add(kind)
        thread.start()

    def _run(self, kind, pending):
        while True:
            with self.lock:
                if not pending:
                    self._active.remove(kind)
                    return
                # 编辑预览共用一个位置，缩略图按主题覆盖。保留对象身份以识别重复的请求 ID。
                key, job = next(iter(pending.items()))
            try:
                image = job.render()
            except Exception as error:
                traceback.print_exc()
                failure = str(error)
            else:
                failure = None
            with self.lock:
                if pending.get(key) is not job:
                    continue
                del pending[key]
                if job.epoch != self.epoch() or job.session is not self.backend.session:
                    continue
                if key is not None:
                    record = self.backend.user_themes.get(key)
                    if not record or record["data"] != job.data:
                        continue
                payload = {"requestId": job.identity} if key is None else {"theme": key}
                if failure is None:
                    try:
                        path = self._save(image, key, job.data)
                    except Exception as error:
                        traceback.print_exc()
                        failure = str(error)
                if failure is None:
                    self.event(kind + "Ready", {**payload, "url": path.resolve().as_uri()})
                else:
                    self.event(kind + "Failed", {**payload, "message": failure})

    def _save(self, image, identity, data):
        if identity is None:
            path = self.folder / f"theme-{uuid4().hex}.png"
            image.save(path, format="PNG")
            return path
        path = theme_thumbnail.cache_path(self.backend._settings_dir, identity, data)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            image.save(temporary, format="PNG")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        self._prune(identity, keep=path)
        return path

    @font_resolution_scope()
    def text_sample(self, params):
        from ..layers.label_layer import LabelLayer, _resolve_size
        from ..pixel_sizes import resolve
        from ..style import Style

        data = self._draft(params)
        kind = str(params["type"])
        if kind not in {"road", "district", "building", "park", "stop"}:
            raise ValueError("unknown label type")
        data = resolve(data, params.get("elementScale", 1))[0]
        cfg = data["labels"][kind]
        text = str(params.get("text", tr("ui.winui_engine.theme_text_sample.c1fff780e0")))
        if not 1 <= len(text) <= 120:
            raise ValueError("sample text must contain 1 to 120 characters")
        scale = float(params.get("renderScale", 1))
        if not math.isfinite(scale) or not 0 < scale <= 8:
            raise ValueError("invalid sample render scale")

        size = _resolve_size(cfg.get("size", {"district": 20, "park": 12}.get(kind, 16)), scale)
        stroke = blur = 0
        if kind in {"road", "district", "park"}:
            stroke = _resolve_size(cfg.get("stroke_width", 1.5 if kind == "park" else 2), scale)
            if kind != "park":
                blur = _resolve_size(cfg.get("stroke_blur", 0), scale)
        if not 0 <= size <= 1600 or not 0 <= stroke <= 100 or not 0 <= blur <= 100:
            raise ValueError("sample size or stroke is too large")

        painter = LabelLayer()
        family = cfg.get("font")
        bold = kind == "district" and bool(cfg.get("bold", False))
        font = painter._get_font(size, family, text=text, bold=bold)
        x0, y0, x1, y1 = font.getbbox(text, stroke_width=round(stroke))
        padding = 24 + 2 * math.ceil(blur * 3)
        width, height = x1 - x0 + padding, y1 - y0 + padding
        color = cfg.get("color", {"district": "#32415A", "park": "#328246"}.get(kind, "#505564"))
        path = self.folder / f"text-{uuid4().hex}.png"
        with Image.new("RGBA", (max(1, width), max(1, height))) as image:
            painter.ctx = SimpleNamespace(image=image, shared={}, style=Style(data))
            painter._aa_k = scale
            painter._render_text((width / 2, height / 2), text, size, color, stroke,
                                 cfg.get("stroke", "#FFFFFF"), font_family=family, bold=bold,
                                 stroke_blur=blur)
            image.save(path)
        resolved = resolve_text_font(family, text=text, bold=bold)
        requested = _candidate_paths(family, bold=bold) if family else []
        substituted = bool(family) and (resolved not in requested or not font_covers(resolved, text))
        return {"url": path.as_uri(), "fontSubstituted": substituted,
                "requestedFont": family, "resolvedFont": resolved.stem if resolved else "",
                "size": size, "strokeWidth": stroke, "strokeBlur": blur}
