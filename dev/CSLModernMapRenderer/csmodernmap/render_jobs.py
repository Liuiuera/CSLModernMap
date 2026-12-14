"""为各输出入口装配统一的渲染作业。"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .cmm.model import RenderJob
from .layers.registry import canonical_layer_key, default_layer_keys


VIEW_KINDS = ("normal", "transit", "web_tile")

# 图层选择属于作业数据；各前端可显式指定，默认值统一从此表装配。
VIEW_PRESETS = {
    "normal": {"layers": default_layer_keys("normal")},
    "transit": {"layers": default_layer_keys("transit")},
    "web_tile": {"layers": default_layer_keys("web_tile")},
}


def build_render_job(
    kind: str,
    *,
    layers: Sequence[str] | None = None,
    width: int | float = 4096,
    height: int | float | None = None,
    zoom: float | None = None,
    element_scale: float = 1.0,
    detail_mode: str = "auto",
    detail: str | None = None,
    derive_params: Mapping[str, Any] | None = None,
    style_override: Mapping[str, Any] | None = None,
    rule_overrides: Sequence[Mapping[str, Any]] | None = None,
) -> RenderJob:
    """根据共享视图预设表构造完整渲染作业。"""
    normalized_kind = str(kind or "normal").strip().lower()
    if normalized_kind not in VIEW_KINDS:
        raise ValueError(f"unknown render job kind: {kind!r}")
    if height is None:
        height = width
    if zoom is None:
        zoom = float(width) / 4096.0
    preset = VIEW_PRESETS[normalized_kind]
    selected = (tuple(canonical_layer_key(item) for item in layers)
                if layers is not None else tuple(preset["layers"]))
    params = dict(derive_params or {})
    from .pixel_sizes import number
    params['elementScale'] = number(element_scale, 'elementScale', positive=True)
    params.setdefault("render_scale", float(zoom))
    return RenderJob(
        kind=normalized_kind,
        layers=selected,
        canvas={"width": int(width), "height": int(height), "zoom": float(zoom)},
        detail_mode=detail if detail is not None else detail_mode,
        derive_params=params,
        style_override=dict(style_override or {}),
        rule_overrides=tuple(dict(item) for item in (rule_overrides or ())),
    )


def build_transit_jobs(
    *,
    width: int | float,
    height: int | float | None = None,
    zoom: float | None = None,
    detail_mode: str = "auto",
    base_layers: Sequence[str] | None = None,
    overlay_layers: Sequence[str] = ("transit", "poi"),
    rule_overrides: Sequence[Mapping[str, Any]] | None = None,
    style_override: Mapping[str, Any] | None = None,
) -> tuple[RenderJob, RenderJob]:
    """返回交通合成所需的底图作业和透明覆盖作业。"""
    shared_rules = tuple(dict(item) for item in (rule_overrides or ()))
    base = build_render_job(
        "transit", width=width, height=height, zoom=zoom,
        detail_mode=detail_mode,
        layers=base_layers if base_layers is not None else default_layer_keys("transit"),
        derive_params={"phase": "base"},
        style_override=style_override,
        rule_overrides=shared_rules,
    )
    overlay = build_render_job(
        "transit", width=width, height=height, zoom=zoom,
        detail_mode="detailed",
        layers=overlay_layers,
        derive_params={"phase": "overlay", "transparent": True},
        style_override=style_override,
        rule_overrides=shared_rules,
    )
    return base, overlay


def build_artwork_job(kind: str, bounds, *, long_edge: int = 4096,
                      rotation: int = 0, element_scale: float = 1.0) -> RenderJob:
    """建立与观察窗口无关的二维作品作业。"""
    from .export_region import dimensions_from_spans, normalize_bounds, oriented_spans, output_rotation

    if kind not in {"normal", "transit"}:
        raise ValueError("Artwork requires a normal or transit map")
    region = normalize_bounds(bounds)
    rotation = output_rotation(rotation)
    spans = oriented_spans(region, rotation)
    return artwork_from_canvas(kind, region, rotation, element_scale, dimensions_from_spans(spans, long_edge), spans)


def artwork_from_canvas(kind, region, rotation, element_scale, size, spans=None):
    """复用出图快照的已解析选区和取整尺寸。"""
    from .export_region import canvas_scale, oriented_spans
    width, height = size
    _, zoom = canvas_scale(width, height, spans or oriented_spans(region, rotation))
    return build_render_job(kind, width=width, height=height, zoom=zoom, detail_mode="detailed",
                            element_scale=element_scale,
                            derive_params={"world_bounds": list(region), "rotation": rotation})
