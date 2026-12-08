"""独立进程渲染入口，向宿主返回进度与结果。"""
from __future__ import annotations

import copy
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image
from csmodernmap import transit

from csmodernmap.services.poi.settings import apply_merge_settings
from csmodernmap.layers.poi_density import poi_density_params
from csmodernmap._paths import resource_dir
from csmodernmap.i18n import detect_lang, set_lang, tr
from csmodernmap.labeling import visibility_overrides
from csmodernmap.poi_profiles import normalize_poi_visibility_snapshot
from csmodernmap.layers.built_area_layer import BuiltAreaLayer
from csmodernmap.layers.district_layer import (
    DistrictLayer, visible_administrative_districts,
)
from csmodernmap.layers.label_layer import LabelLayer
from csmodernmap.layers.poi_icon_layer import POIIconLayer
from csmodernmap.layers.registry import layer_directory
from csmodernmap.layers.transport_layer import TransportLayer
from csmodernmap.layers.water_layer import WaterLayer
from csmodernmap.layers.watermark_layer import WatermarkLayer
from csmodernmap.layers.zone_layer import ZoneLayer
from csmodernmap.cmm import load_document
from csmodernmap.render_jobs import RegionPolicy, build_render_job, build_transit_jobs
from csmodernmap.terrain import resolve_terrain_config
from csmodernmap.renderer import (
    AUTO_THRESHOLD,
    DISK_BACK_MIN_PIXELS,
    EST_BYTES_PER_PIXEL,
    SAFE_FULL_IMAGE_PEAK,
    Renderer,
)
from csmodernmap.spots import (
    has_traffic,
    pick_region_for_policy,
)
from csmodernmap.style import (
    Style,
    load_style,
    strip_retired_region_palette_fields,
)
from csmodernmap.system_info import available_memory_gb

from .export_region import output_dimensions, size_pair


_CLASS_BY_KEY = {item.settings_key: item.layer_cls for item in layer_directory()}

_THUMB_MAX_EDGE = 2048

SPACING_RANGE = (200, 800)


def _load_ui_style(ui: dict, stem: str) -> Style:
    overrides = ui["style_overrides"]
    if stem in overrides:
        data = copy.deepcopy(overrides[stem])
        style = Style(strip_retired_region_palette_fields(data))
    else:
        style_path = resource_dir("styles") / f"{stem}.yaml"
        style = load_style(str(style_path))
    style.data["_poi_mapping_override"] = ui.get("poi_mapping_override", "")
    _attach_poi_runtime_state(style, ui)
    from .pixel_sizes import validate
    validate(style.data)
    return style


def _attach_poi_runtime_state(style: Style, ui: dict) -> None:
    """解析持久化主题后附加本次作业的 POI 控制项。"""
    style.data.setdefault("poi_icons", {})["use_game_names"] = bool(ui.get("poi_game_names", False))
    style.data.setdefault("roads", {})["use_game_names"] = bool(ui.get("road_game_names", False))
    profile = ui.get("poi_profile")
    visibility = ui.get("poi_visibility_snapshot")
    if not isinstance(profile, dict) or not isinstance(visibility, dict):
        return
    cfg = style.data.setdefault("poi_icons", {})
    cfg["active_profile"] = copy.deepcopy(profile)
    cfg["visibility_snapshot"] = normalize_poi_visibility_snapshot(visibility)


def _auto_memory_decision(
    render_size: int,
    aa_rate: int = 1,
    available_bytes: int | None = None,
) -> dict:
    size = max(1, int(render_size))
    aa = max(1, int(aa_rate))
    estimated = (size * aa) ** 2 * EST_BYTES_PER_PIXEL
    available = available_bytes
    if available is None:
        memory_gb = available_memory_gb()
        available = int(memory_gb * 1024 ** 3) if memory_gb is not None else None
    low_memory = size > AUTO_THRESHOLD or estimated > SAFE_FULL_IMAGE_PEAK
    if available is not None:
        low_memory = low_memory or estimated > int(available * 0.55)
    disk = low_memory and size * size >= DISK_BACK_MIN_PIXELS
    return {
        "policy": "auto",
        "memory_friendly": bool(low_memory),
        "disk_backing": bool(disk),
        "tile_size": 0,
        "estimated_peak": int(estimated),
        "available_memory": available,
    }


def _build_normal_renderer(
    ui: dict,
    style: str,
    layers: list,
    render_size: int,
    preview: bool,
    job_kind: str,
    *, poi_sublayer: str | None = None,
) -> Renderer:
    canvas_w, canvas_h = size_pair(render_size)
    edge = max(canvas_w, canvas_h)
    # 静态导出没有交互缩放，内容由图层和 PNG 图标密度决定，不读取停用的全局细节或尺寸选项。
    detail_mode = "auto" if preview else "detailed"
    s = _load_ui_style(ui, style)
    s.data.setdefault("roads", {})["accurate_intersections"] = bool(ui.get("accurate_intersections", True))
    terrain_cfg = s.data["terrain"] = resolve_terrain_config(
        s.data.get("terrain", {}), ui.get("terrain"))
    terrain_cfg["ground"] = {"enabled": False}
    renderer = Renderer(
        s, width=canvas_w, height=canvas_h,
        rotation=ui["rotation"],
        detail_mode=detail_mode,
    )
    renderer.parallel_workers = 0
    poi_cfg = s.data.setdefault("poi_icons", {})
    poi_cfg["show_name"] = True
    poi_cfg["name_filters"] = {"player": True, "important": True}
    for owner in ("building", "transit"):
        poi_cfg.setdefault(owner, {})["enabled"] = True
        poi_cfg[owner]["show_name"] = True
    _apply_poi_display_settings(poi_cfg, ui, legacy=False)
    transports_cfg = s.data.setdefault("transports", {})
    transports_cfg["enabled"] = list(ui["transit_types"])
    transports_cfg["enabled_line_ids"] = ui.get("transit_line_ids")
    station_cfg = transports_cfg.setdefault("station", {})
    metro = ui["merge_overrides"].get("metro", {})
    station_cfg["merge_enabled"] = bool(metro.get("enabled", ui["merge_enabled"]))
    station_cfg["merge_range"] = float(metro.get("distance", ui["merge_distance"]))
    station_cfg["merge_overrides"] = ui["merge_overrides"]
    map_options = ui.get("map_transport") if job_kind != "transit" and "metro" in layers else None
    if map_options is not None:
        _configure_transport(s, ui, map_options["types"], map_options, map_options["stations"])
    decision = _auto_memory_decision(edge)
    renderer.memory_friendly = decision["memory_friendly"]
    renderer.disk_backing = decision["disk_backing"]
    renderer.tile_size = decision["tile_size"]
    renderer._cslm_memory_decision = decision
    for name in layers:
        cls = _CLASS_BY_KEY[name]
        if preview and cls is BuiltAreaLayer:
            continue
        if cls is WaterLayer:
            if preview:
                renderer.add_layer(WaterLayer(
                    upscale=1, smooth_iters=2,
                    rdp_epsilon=6.0, min_area=250))
            else:
                renderer.add_layer(
                    WaterLayer(
                        upscale=4,
                        smooth_iters=6,
                        rdp_epsilon=3.0,
                        min_area=45,
                    )
                )
        elif cls is DistrictLayer:
            renderer.add_layer(DistrictLayer(
                show_ids=ui["district_ids"]))
        elif cls is ZoneLayer:
            renderer.add_layer(ZoneLayer(
                show_ids=ui["park_ids"]))
        elif cls is LabelLayer:
            renderer.add_layer(LabelLayer(
                rule_overrides=visibility_overrides(
                    road=ui["road_names"],
                    district=ui["district_names"],
                    park=ui.get("park_names"),
                ),
                name_filters={
                    "road_player_names": ui.get("road_player_names", True),
                    "road_asset_names": ui.get("road_asset_names", False),
                },
            ))
        elif cls is TransportLayer and map_options is not None:
            _add_transport_overlay(renderer)
        elif cls is POIIconLayer:
            renderer.add_layer(POIIconLayer(sublayer="building" if map_options is not None else poi_sublayer))
        else:
            layer = cls()
            if cls is WatermarkLayer:
                layer._custom_text = ui["watermark_text"]
            renderer.add_layer(layer)
    selected_layers = tuple(layer.name for layer in renderer._layers)
    if job_kind == "transit":
        renderer.render_job, _overlay_job = build_transit_jobs(
            width=canvas_w, height=canvas_h,
            zoom=edge / 4096.0, detail_mode=detail_mode,
            base_layers=selected_layers,
        )
    else:
        renderer.render_job = build_render_job(
            job_kind, layers=selected_layers,
            width=canvas_w, height=canvas_h,
            zoom=edge / 4096.0, detail_mode=detail_mode,
        )
    from . import pixel_sizes
    scale = ui.get('elementScale', 1.0)
    pixel_sizes.prepare_style(s, scale)
    renderer.render_job.derive_params['elementScale'] = scale
    return renderer


def _apply_poi_display_settings(cfg: dict, ui: dict, *, legacy: bool = True) -> None:
    cfg["show_decorative_pois"] = ui.get("show_decorative_pois", True)
    # 城市专属设施选择属于对象排除规则，独立于配置的展示方式。
    cfg["facility_selection"] = copy.deepcopy(ui.get("facility_poi_overrides", {}))
    if legacy:
        # 地铁继续使用独立的编辑流程和旧控件。
        apply_merge_settings(cfg, ui)
        cfg["hidden_categories"] = list(ui.get("poi_hidden_categories", ()))
        cfg["visual_merge_enabled"] = bool(ui.get("merge_enabled", True))
        cfg["visual_merge_distance"] = float(ui.get("merge_distance", 100.0))
        grid, count = poi_density_params(ui.get("poi_density", "auto"))
        cfg.setdefault("grid_size", grid)
        cfg.setdefault("max_per_cell", count)
        return
    # 配置负责语义合并与可见性；PNG 布局仍使用主题显示网格，停用的界面合并字段不能充当门槛。
    cfg["hidden_categories"] = list(ui.get("poi_hidden_categories", ()))
    for key in ("visual_merge_enabled",
                "visual_merge_distance",
                "merge_enabled", "merge_distance", "merge_overrides",
                "facility_hierarchy",
                "facility_child_min_zoom"):
        cfg.pop(key, None)


def _add_transport_overlay(renderer):
    renderer.add_layer(TransportLayer(transit_view=True))
    renderer.add_layer(POIIconLayer(transit_only=True, force_detail=True))


def _configure_transport(style, ui, types, opts, stations, abstract=False):
    cfg = style.data.setdefault("transports", {})
    cfg["enabled"] = list(types)
    if "line_width" in opts:
        previous = cfg.get("width", 3)
        width = cfg["width"] = opts["line_width"]
        if width != previous:
            for type_style in cfg.get("types", {}).values():
                type_style["width"] = type_style["width"] * width / previous if previous else width
    poi_cfg = style.data.setdefault("poi_icons", {})
    visibility = poi_cfg.get("visibility_snapshot")
    if visibility:
        visibility["icons"]["transit"] = bool(opts.get("facilities_enabled", True))
        visibility["names"]["transit"] = opts.get("station_name_placement", "icon") == "icon"
    facility = poi_cfg.setdefault("transit", {})
    if "facility_icon_size" in opts:
        facility["icon_size"] = opts["facility_icon_size"]
    if "station_name_size" in opts:
        facility["transit_name_size"] = opts["station_name_size"]
    if "line_ids" in opts:
        raw_ids = opts["line_ids"]
        cfg["enabled_line_ids"] = None if raw_ids is None else [int(value) for value in raw_ids]
    cfg["abstract"] = bool(abstract)
    cfg["lines_visible"] = bool((opts.get("layers") or {}).get("lines", True))
    cfg["line_color_mode"] = opts.get("line_color_mode", "game")
    cfg["auto_color"] = False
    station_cfg = dict(cfg.get("station") or {})
    station_cfg["enabled"] = bool(stations) and bool(opts.get("stations", True))
    station_cfg["min_zoom"] = 0.0
    if "station_diameter" in opts:
        station_cfg["diameter"] = opts["station_diameter"]
    metro = ui["merge_overrides"].get("metro", {})
    st_enabled = bool(metro.get("enabled", ui["merge_enabled"]))
    st_range = float(metro.get("distance", ui["merge_distance"]))
    station_cfg["merge_enabled"] = bool(opts.get("merge_enabled", st_enabled))
    station_cfg["merge_range"] = float(opts.get("merge_range", st_range))
    station_cfg["merge_overrides"] = ui["merge_overrides"]
    if "station_size" in opts:
        raise ValueError('station_size is retired; update the theme settings')
    names_cfg = dict(station_cfg.get("names") or {})
    if "station_name_size" in opts:
        names_cfg["size"] = opts["station_name_size"]
    names_cfg["enabled"] = opts.get("station_name_placement", "icon") == "station"
    station_cfg["names"] = names_cfg
    cfg["station"] = station_cfg
    label_cfg = copy.deepcopy(cfg.get("label") or {})
    label_cfg["enabled"] = bool(opts.get("line_label_enabled", True))
    label_cfg["min_zoom"] = 0.0
    if "line_label_interval" in opts:
        label_cfg["repeat_interval"] = opts["line_label_interval"]
    cfg["label"] = label_cfg
    transit_view_cfg = copy.deepcopy(cfg.get("transit_view") or {})
    transit_view_cfg["label_preset"] = opts.get("line_label_style", "split-sign")
    if "line_label_size" in opts:
        transit_view_cfg["label_size"] = opts["line_label_size"]
    if "line_label_interval" in opts:
        transit_view_cfg["label_repeat_interval"] = opts["line_label_interval"]
    cfg["transit_view"] = transit_view_cfg


def _build_transit_renderer(
    ui: dict,
    style: str,
    types: list,
    render_size,
    stations: bool = True,
    abstract: bool = False,
    pure: bool = False,
    opts: dict | None = None,
) -> Renderer:
    if isinstance(render_size, tuple):
        canvas_w, canvas_h = int(render_size[0]), int(render_size[1])
    else:
        canvas_w = canvas_h = int(render_size)
    opts = opts or {}
    if pure:
        raise ValueError("原生地铁 PNG 已退役，请使用 RMP 工程编辑器")
    s = _load_ui_style(ui, style)
    from . import pixel_sizes
    pixel_sizes.validate(s.data)
    _configure_transport(s, ui, types, opts, stations, abstract)
    poi_cfg = copy.deepcopy(s.data.setdefault("poi_icons", {}))
    # POI 图标及名称可见性来自共享图层快照；旧交通视图开关不得再增加第二道门槛。
    poi_cfg["show_name"] = True
    poi_cfg["enabled"] = True
    for owner in ("building", "transit"):
        poi_cfg.setdefault(owner, {})["show_name"] = True
        poi_cfg[owner]["enabled"] = True
    poi_cfg["name_filters"] = {"player": True, "important": True}
    _apply_poi_display_settings(poi_cfg, ui, legacy=False)
    s.data["poi_icons"] = poi_cfg
    renderer = Renderer(
        s, width=canvas_w, height=canvas_h, rotation=ui["rotation"])
    renderer.parallel_workers = 0
    renderer.transparent = True
    decision = _auto_memory_decision(max(canvas_w, canvas_h))
    renderer.memory_friendly = decision["memory_friendly"]
    renderer.disk_backing = decision["disk_backing"]
    renderer.tile_size = decision["tile_size"]
    renderer._cslm_memory_decision = decision
    _add_transport_overlay(renderer)
    _base_job, overlay_job = build_transit_jobs(
        width=canvas_w, height=canvas_h,
        zoom=float(max(canvas_w, canvas_h)) / 4096.0,
        detail_mode="auto",
    )
    renderer.render_job = overlay_job
    for key in ('label_scale', 'icon_scale', 'legend_scale'):
        if key in opts:
            raise ValueError(f'{key} is retired; update the theme settings')
    pixel_sizes.prepare_style(s, ui.get('elementScale', 1.0))
    renderer.render_job.derive_params['elementScale'] = ui.get('elementScale', 1.0)
    return renderer


def _transit_base_layers(layers, opts):
    hidden = {"metro", "poi", "label", "watermark"}
    for option, names in (("base_water", ("water",)), ("base_road", ("road",)),
                          ("base_district", ("district", "zone"))):
        if not opts.get(option, True):
            hidden.update(names)
    return [name for name in layers if name not in hidden]


def _parse_for_render(file: str, progress: Callable | None) -> Any:
    """直接把源文件解析为标准 CMM 文档；派生服务和旧版兼容视图由 DocumentSession 按需创建。"""
    return load_document(file, progress=progress, validate=False)


def _session_for(document: Any) -> Any:
    """返回并缓存与指定文档绑定的 DocumentSession。"""
    from csmodernmap.cmm.session import DocumentSession

    session = getattr(document, "_session", None)
    if session is None:
        session = DocumentSession(document=document)
        document._session = session
    return session


def _attach_traffic(mapdata: Any) -> tuple[str, str]:
    snap = getattr(mapdata, "traffic", None)
    if snap and getattr(snap, "segments", None):
        n = len(snap.segments)
        paused = getattr(snap, "simulation_paused", False)
        suffix = " (暂停)" if paused else ""
        return tr("gui.status.traffic_embedded", n=n) + suffix, "#16a34a"
    return tr("gui.status.no_traffic"), "#888888"


def _extract_zone_items(mapdata: Any) -> tuple[list, list]:
    districts = [
        (d.id, d.name or tr("gui.zone.district_fallback", id=d.id))
        for d in visible_administrative_districts(mapdata)
        if d.grid_points or len(d.points or ()) >= 3
    ]
    parks = [
        (p.id, (p.name or tr("gui.zone.park_fallback", id=p.id))
         + (f"（{p.ptype}）" if p.ptype else ""))
        for p in mapdata.parks
        if (p.grid_points or len(p.points or ()) >= 3)
        and (p.ptype or "").strip().lower() not in ("none", "0")
    ]
    return districts, parks


def _extract_city_info(mapdata: Any) -> dict:
    snap = getattr(mapdata, "traffic", None)
    got_traffic = bool(snap and getattr(snap, "segments", None))
    traff = len(snap.segments) if got_traffic else 0
    return {
        "name": (getattr(mapdata, "city_name", "") or "").strip()
        or tr("gui.status.city_unknown"),
        "generated": (getattr(mapdata, "generated", "") or "").strip() or "—",
        "buildings": int(len(getattr(mapdata, "buildings", ()) or ())),
        "districts": len(visible_administrative_districts(mapdata)),
        "parks": int(len(getattr(mapdata, "parks", ()) or ())),
        "transports": int(len(getattr(mapdata, "transports", ()) or ())),
        "forests": int(len(getattr(mapdata, "forests", ()) or ())),
        "nodes": int(len(getattr(mapdata, "nodes", ()) or ())),
        "segments": int(len(getattr(mapdata, "segments", ()) or ())),
        "traffic": traff if got_traffic else -1,
    }


def _build_context(mapdata: Any, ui: dict) -> dict:
    traffic_status = _attach_traffic(mapdata)
    districts, parks = _extract_zone_items(mapdata)
    return {
        "city_info": _extract_city_info(mapdata),
        "traffic_status": traffic_status,
        "district_items": districts,
        "park_items": parks,
    }


def _resolve_region(job: dict, mapdata: Any) -> tuple[Any, int, bool, Any]:
    """解析作业区域：固定区域或可序列化区域策略（子进程内执行）。

    返回 ``(region, out_size, is_region, center)``。center 为策略选中的
    区域中心（随机特写避让用），无法确定时为 None。
    """
    region = job.get("region")
    center = None
    policy_raw = job.get("region_policy")
    if policy_raw:
        policy = RegionPolicy.from_dict(policy_raw)
        region, center = pick_region_for_policy(mapdata, policy)
    out_size = int(job["size"])
    return region, out_size, region is not None, center


def _job_canvas(job, region, edge):
    return size_pair(job["output_size"]) if job.get("output_size") else output_dimensions(
        region, edge, job.get("ui", {}).get("rotation", 0))


def _make_thumbnail(image: Image.Image) -> Image.Image:
    width, height = image.size
    scale = min(1.0, _THUMB_MAX_EDGE / max(width, height, 1))
    if scale >= 1.0:
        return image.copy()
    target = (max(1, int(round(width * scale))),
              max(1, int(round(height * scale))))
    return image.resize(target, Image.LANCZOS)


def run_render_task(
    job: dict,
    *,
    progress: Callable[[float, str], None] | None = None,
    mapdata_cache: dict | None = None,
    session=None,
    check_cancel=lambda: None,
) -> dict:
    """在同一进程内同步执行一个渲染任务并返回结果负载。

    mapdata_cache: 传入跨任务复用的 {file: mapdata} 字典可避免重复解析。
    """
    from .progress import StageTimer
    timer = StageTimer()
    t0 = time.time()
    file = job["file"]

    def p_parse(pct: float, msg: str) -> None:
        if progress is not None:
            if hasattr(progress, "phase"):
                progress.phase = "load"
            progress(pct * 0.40, tr("gui.status.parsing", msg=msg))

    def p_render(pct: float, msg: str) -> None:
        if progress is not None:
            if hasattr(progress, "phase"):
                progress.phase = "render"
            progress(0.40 + pct * 0.60, msg)

    timer.start("load.xml")
    check_cancel()
    cache = mapdata_cache if mapdata_cache is not None else {}
    document = session.document if session is not None else cache.get(file)
    if document is None:
        document = _parse_for_render(file, p_parse)
        cache[file] = document
    growth_frame = None
    if job.get("growthStage", 100) < 100:
        from .city_growth import GROWTH_LAYERS, GrowthIndex
        session = session if session is not None else _session_for(document)
        growth_frame = GrowthIndex.for_session(session), job["growthStage"]
        job = {**job, "layers": [layer for layer in job["layers"] if layer in GROWTH_LAYERS]}
    elif job.get("satellite_composite_path"):
        document._satellite_composite = Path(job["satellite_composite_path"]).read_bytes()
    if job.get("growthStage", 100) == 100 and job.get("satellite_filtered_path"):
        document._satellite_filtered = (tuple(job["satellite_filter_key"]),
                                        Path(job["satellite_filtered_path"]).read_bytes())
    timer.end("load.xml")
    timer.start("derive.session")
    session = session if session is not None else _session_for(document)
    mapdata = session._legacy_view()
    timer.end("derive.session")

    timer.start("build_context")
    context = _build_context(mapdata, job["ui"])
    if getattr(mapdata, "traffic", None) is not None:
        document.traffic = mapdata.traffic
    timer.end("build_context")

    timer.start("resolve_region")
    region, out_size, is_region, region_center = _resolve_region(job, mapdata)
    timer.end("resolve_region")
    timer.start("build_renderer")
    renderer = _build_normal_renderer(
        job["ui"], job["style"], job["layers"], _job_canvas(job, region, out_size),
        preview=bool(job.get("preview")),

        job_kind=job.get("job_kind", "normal"),
    )
    renderer.growth_frame = growth_frame
    aa_rate = 2 if job.get("aa") else 1
    renderer.preview_callback = None if job.get("final_png") else getattr(progress, "preview", None)
    renderer.cancel_check = check_cancel
    decision = _auto_memory_decision(out_size, aa_rate=aa_rate)
    renderer.memory_friendly = decision["memory_friendly"]
    renderer.disk_backing = decision["disk_backing"]
    renderer.tile_size = decision["tile_size"]
    renderer._cslm_memory_decision = decision
    timer.end("build_renderer")
    timer.start("render.layers")
    check_cancel()
    image = renderer.render(
        document,
        progress=p_render,
        region=region,
        aa_downsample=aa_rate,
        session=session,
    )
    timer.end("render.layers")
    check_cancel()
    timer.start("output.thumbnail")
    thumbnail = None if job.get("final_png") else _make_thumbnail(image)
    timer.end("output.thumbnail")
    elapsed = time.time() - t0
    stats = dict(renderer.last_stats)
    stats["_memory_decision"] = getattr(
        renderer, "_cslm_memory_decision", None)
    timer.merge_into(stats)
    return {
        "image": image,
        "thumbnail": thumbnail,
        "size": out_size,
        "stats": stats,
        "elapsed": elapsed,
        "is_region": is_region,
        "region_center": region_center,
        "context": context,
    }


class TransitSelectionError(ValueError):
    """路线选择不满足渲染要求，可直接向用户展示。"""


def write_growth_gif(job, target, *, session, progress, check_cancel):
    from .city_growth import GROWTH_LAYERS

    start, end, duration_ms = job["growthPlayback"]
    stages = (*range(start, end, 5), end)
    job = {**job, "layers": [layer for layer in job["layers"] if layer in GROWTH_LAYERS]}
    frames = []

    def render(stage, index):
        progress(0.9 * index / len(stages), f"GIF · {index + 1}/{len(stages)}")
        return run_render_task({**job, "growthStage": stage}, session=session, check_cancel=check_cancel)

    try:
        # Build one palette from both endpoints before accumulating indexed frames.
        result = render(end, 0)
        stats = result["stats"]
        with result["image"] as final, render(start, 1)["image"] as initial:
            scale = min(1, 256 / max(final.size))
            width, height = (max(1, round(edge * scale)) for edge in final.size)
            swatches = Image.new("RGB", (width, height * 2))
            for index, image in enumerate((initial, final)):
                with image.resize((width, height), Image.Resampling.LANCZOS) as sample:
                    swatches.paste(sample, (0, index * height))
            palette = swatches.quantize(colors=256)

            def quantize(image):
                check_cancel()
                with image.convert("RGB") as rgb:
                    return rgb.quantize(palette=palette, dither=Image.Dither.NONE)

            frames.append(quantize(initial))
            last = quantize(final)
        frames.append(last)
        for index, stage in enumerate(stages[1:-1], 2):
            with render(stage, index)["image"] as image:
                frames.insert(-1, quantize(image))
        progress(0.9, f"GIF · {tr('gui.progress.scene.write')}")
        # Distribute whole GIF centiseconds so the encoded delays sum to the requested time.
        count = len(stages)
        ticks = duration_ms // 10
        durations = [10 * ((i + 1) * ticks // count - i * ticks // count) for i in range(count)]
        frames[0].save(target, format="GIF", save_all=True, append_images=frames[1:],
                       duration=durations, loop=0, optimize=True)
        check_cancel()
        return stats
    finally:
        for frame in frames:
            frame.close()


def _render_transit_base(job, document, session, canvas_size, region, *, progress=None):
    """普通交通导出与草稿共用底图及其弱化、普通地点设置。"""
    ui, style = job["ui"], job["style"]
    opts = job["opts"] or {}
    aa_rate = int(job.get("aa") or 1)
    base_layers = _transit_base_layers(list(job["layers"]), opts)
    renderer = _build_normal_renderer(ui, style, base_layers, canvas_size,
                                      preview=False, job_kind="transit")
    decision = _auto_memory_decision(max(canvas_size), aa_rate=aa_rate)
    renderer.memory_friendly = decision["memory_friendly"]
    renderer.disk_backing = decision["disk_backing"]
    renderer.tile_size = decision["tile_size"]
    renderer._cslm_memory_decision = decision
    image = renderer.render(document, progress=progress, region=region,
                            aa_downsample=aa_rate, session=session)
    ordinary_mode = str(opts.get("ordinary_pois", "hidden"))
    ordinary_image = None
    if ordinary_mode in {"dim", "visible"}:
        ordinary_ui = {**ui, "poi_transit": False, "poi_building": True,
                       "text_enabled": True, "poi_names": True}
        ordinary = _build_normal_renderer(ordinary_ui, style, ["poi"], canvas_size,
                                           False, "normal", poi_sublayer="building")
        ordinary.transparent = True
        ordinary_image = ordinary.render(document, region=region,
                                         aa_downsample=aa_rate, session=session)
        if ordinary_mode == "dim":
            image = Image.alpha_composite(image.convert("RGBA"), ordinary_image.convert("RGBA")).convert("RGB")
    mask_override = opts.get("transit_mask")
    if mask_override is None:
        config = (renderer.style.data.get("transports") or {}).get("transit_view") or {}
        try:
            mask = float(config.get("mask_intensity", 0.5))
        except (TypeError, ValueError):
            mask = 0.5
    else:
        try:
            mask = float(mask_override)
        except (TypeError, ValueError):
            mask = 0.0
    mask = max(0.0, min(1.0, mask))
    if mask > 0:
        image = Image.blend(image, Image.new("RGB", image.size, (255, 255, 255)), mask)
    if ordinary_mode == "visible" and ordinary_image is not None:
        image = Image.alpha_composite(image.convert("RGBA"), ordinary_image.convert("RGBA")).convert("RGB")
    return image, renderer


def run_interchanges_task(job, *, session, progress, check_cancel):
    from .interchanges import render_interchange_request
    from .i18n import tr
    from PIL import Image

    def render_region(region, size):
        check_cancel()
        renderer = _build_normal_renderer(job["ui"], job["style"], job["layers"],
            int(size) * (2 if job["aa"] else 1), preview=False, job_kind="normal")
        image = renderer.render(session.document, region=region, final_size=int(size), session=session)
        if job["aa"] and image.size != (int(size), int(size)):
            image = image.resize((int(size), int(size)), Image.LANCZOS)
        return image

    image, interchanges = render_interchange_request(session._legacy_view(), render_region, job["request"], progress=progress)
    if not interchanges:
        raise RuntimeError(tr("gui.error.no_interchange"))
    return {"image": image, "stats": {"interchange_count": len(interchanges)}}


def run_transit_task(
    job: dict,
    *,
    progress: Callable[[float, str], None] | None = None,
    mapdata_cache: dict | None = None,
    session=None,
) -> dict:
    """分两段渲染公共交通底图和线路。"""
    t0 = time.time()
    file = job["file"]
    ui = job["ui"]
    style = job["style"]
    types = list(job["types"])
    opts = job["opts"] or {}
    layers = list(job["layers"])
    aa_rate = int(job.get("aa") or 1)
    region = job.get("region")
    watermark_text = job.get("watermark_text")

    def p_parse(pct: float, msg: str, stage=None) -> None:
        if progress is not None:
            progress.phase = "load"
            progress(pct * 0.30, tr("gui.status.parsing", msg=msg), stage)

    def p_render(pct: float, msg: str, stage=None) -> None:
        if progress is not None:
            progress.phase = "base"
            progress(0.30 + pct * 0.55, msg, stage)

    def p_transit(pct: float, msg: str, stage=None) -> None:
        if progress is not None:
            progress.phase = "transit"
            start, share = (0.30, 0.67) if opts.get("pure") else (0.85, 0.12)
            progress(start + pct * share, msg, stage)

    p_parse.supports_stage_progress = True
    p_render.supports_stage_progress = True
    p_transit.supports_stage_progress = True

    cache = mapdata_cache if mapdata_cache is not None else {}
    document = session.document if session is not None else cache.get(file)
    if document is None:
        document = _parse_for_render(file, p_parse)
        cache[file] = document
    session = session if session is not None else _session_for(document)
    mapdata = session._legacy_view()
    present_types = {
        transit.normalize_type(item.type) for item in mapdata.transports
    }
    types = [item for item in types if item in present_types]
    if opts.get("pure"):
        raise ValueError("原生地铁 PNG 已退役，请使用 RMP 工程编辑器")
    # 空选择只绘制底图；有选择但文档中没有对应交通数据时报告错误。
    if job["types"] and not types and opts.get("line_ids") != []:
        raise ValueError(tr("gui.transit.no_transport"))
    context = _build_context(mapdata, ui)
    if getattr(mapdata, "traffic", None) is not None:
        document.traffic = mapdata.traffic

    region, out_size, _is_region, _center = _resolve_region(job, mapdata)
    canvas_size = _job_canvas(job, region, out_size)
    img, r_base = _render_transit_base(job, document, session, canvas_size, region,
                                      progress=p_render)
    stats = dict(r_base.last_stats)
    # 空线路选择仍允许没有服务线路的设施。
    r_tr = _build_transit_renderer(
        ui, style, types, canvas_size,
        stations=bool(opts["stations"]),
        abstract=bool(opts.get("abstract", False)), opts=opts)
    decision = _auto_memory_decision(out_size, aa_rate=aa_rate)
    r_tr.memory_friendly = decision["memory_friendly"]
    r_tr.disk_backing = decision["disk_backing"]
    r_tr.tile_size = decision["tile_size"]
    r_tr._cslm_memory_decision = decision
    img_tr = r_tr.render(document, region=region, aa_downsample=aa_rate,
                         progress=p_transit, session=session)
    img = img.convert("RGBA")
    img.alpha_composite(img_tr)
    img = img.convert("RGB")
    stats["transit_overlay"] = r_tr.last_stats.get("transport", 0)
    if "transit_layout" in r_tr.last_stats:
        stats["transit_layout"] = r_tr.last_stats["transit_layout"]
    stats["_memory_decision"] = getattr(
        r_base, "_cslm_memory_decision", None)
    is_region = region is not None

    if "watermark" in layers:
        WatermarkLayer.draw_on_image(
            img, r_tr.style, mapdata,
            custom_text=watermark_text,
        )
    elapsed = time.time() - t0
    return {
        "image": img,
        "thumbnail": None if job.get("final_png") else _make_thumbnail(img),
        "size": out_size,
        "stats": stats,
        "elapsed": elapsed,
        "is_region": is_region,
        "context": context,
    }


class _WorkerProgress:
    """把渲染器进度事件转发到结果队列，并记录完整任务生命周期的阶段耗时。"""

    supports_stage_progress = True

    def __init__(self, result_q: Any, serial=None, source_file=None):
        from .progress import ProgressEmitter, StageTimer
        self._result_q = result_q
        self._serial = serial
        self._source_file = source_file
        self._timer = StageTimer()
        self._phase = "render"
        self._emitter = ProgressEmitter(self._emit, phase="render")

    @property
    def phase(self) -> str:
        return self._phase

    @phase.setter
    def phase(self, value: str) -> None:
        self._phase = value
        self._emitter.phase = value

    @property
    def timer(self):
        return self._timer

    @property
    def _sink(self):
        return self._emitter._sink

    def _emit(self, event) -> None:
        self._result_q.put(("progress_event", event))

    def preview(self, image, phase: str) -> None:
        self._result_q.put(("preview", self._serial, self._source_file,
                            image, phase))

    def __call__(self, pct: float, msg: str,
                 stage: tuple[str, float] | None = None) -> None:
        self._emitter(pct, msg, stage)

    def emit(self, phase: str, phase_fraction, overall_fraction, message: str) -> None:
        from .progress import ProgressEvent
        event = ProgressEvent(phase, phase_fraction, overall_fraction, message)
        self._result_q.put(("progress_event", event))


def worker_loop(job_q: Any, result_q: Any) -> None:
    # 语言是进程级全局：本进程是 spawn 出来的，不主动初始化就会停在模块默认的
    # 中文，于是英文界面下渲染进度与导出提示仍是中文（渲染器里的 tr() 白键化）。
    # 父进程在 spawn 前把语言写进了 CSLMM_LANG，detect_lang() 优先读它。
    set_lang(detect_lang())
    cache: dict = {}
    while True:
        job = job_q.get()
        if job is None:
            break
        try:
            progress_cb = _WorkerProgress(result_q, job.get("serial"), job.get("file"))
            kind = job.get("kind", "normal")
            if kind == "transit":
                result = run_transit_task(
                    job, progress=progress_cb, mapdata_cache=cache)
            else:
                result = run_render_task(
                    job, progress=progress_cb, mapdata_cache=cache)
            if job.get("png_path"):
                from .export import export_png
                image = result.pop("image")
                result["image_size"] = image.size
                result["png_path"] = export_png(image, job["png_path"])
                result.pop("thumbnail", None)
            result["serial"] = job.get("serial")
            result_q.put(("done", result))
        except Exception as exc:  # noqa: BLE001 - 任务失败通过队列交还宿主
            from .task_error import capture_error
            diagnostic = capture_error(exc, stage=progress_cb.phase,
                input_error=isinstance(exc, TransitSelectionError))
            diagnostic["serial"] = job.get("serial")
            result_q.put(("error", diagnostic))
