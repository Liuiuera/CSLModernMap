"""普通地图、交通图和成长动画共用的渲染函数。"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Callable

from PIL import Image
from csmodernmap import transit

from csmodernmap._paths import resource_dir
from csmodernmap.i18n import tr
from csmodernmap.labeling import visibility_overrides
from csmodernmap.layers.district_layer import DistrictLayer
from csmodernmap.layers.label_layer import LabelLayer
from csmodernmap.layers.poi_icon_layer import POIIconLayer
from csmodernmap.layers.registry import layer_directory
from csmodernmap.layers.transport_layer import TransportLayer
from csmodernmap.layers.water_layer import WaterLayer
from csmodernmap.layers.watermark_layer import WatermarkLayer
from csmodernmap.layers.zone_layer import ZoneLayer
from csmodernmap.cmm import DocumentSession
from csmodernmap.render_jobs import RegionPolicy, build_render_job, build_transit_jobs
from csmodernmap.terrain import resolve_terrain_config
from csmodernmap.renderer import Renderer
from csmodernmap.spots import pick_region_for_policy
from csmodernmap.style import (
    Style,
    load_style,
    strip_retired_region_palette_fields,
)

from .export_region import output_dimensions, size_pair
from .view_settings import station_merge_options


_CLASS_BY_KEY = {item.settings_key: item.layer_cls for item in layer_directory()}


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
    return style


def _attach_poi_runtime_state(style: Style, ui: dict) -> None:
    """解析持久化主题后附加本次作业的 POI 控制项。"""
    cfg = style.data.setdefault("poi_icons", {})
    cfg["use_game_names"] = bool(ui.get("poi_game_names", False))
    style.data.setdefault("roads", {})["use_game_names"] = bool(ui.get("road_game_names", False))
    profile = ui.get("poi_profile")
    visibility = ui.get("poi_visibility_snapshot")
    if profile is not None and visibility is not None:
        cfg["active_profile"] = profile
        cfg["visibility_snapshot"] = visibility


def _build_normal_renderer(
    ui: dict,
    style: str,
    layers: list,
    render_size: int | tuple[int, int],
    job_kind: str,
    *,
    poi_sublayer: str | None = None,
) -> Renderer:
    canvas_w, canvas_h = size_pair(render_size)
    edge = max(canvas_w, canvas_h)
    s = _load_ui_style(ui, style)
    s.data.setdefault("roads", {})["accurate_intersections"] = bool(ui.get("accurate_intersections", True))
    terrain_cfg = s.data["terrain"] = resolve_terrain_config(
        s.data.get("terrain", {}), ui.get("terrain"))
    terrain_cfg["ground"] = {"enabled": False}
    renderer = Renderer(
        s, width=canvas_w, height=canvas_h,
        rotation=ui["rotation"],
        detail_mode="detailed",
    )
    renderer.parallel_workers = 0
    renderer.disk_backing = True
    _apply_poi_display_settings(s.data["poi_icons"], ui)
    transports_cfg = s.data.setdefault("transports", {})
    transports_cfg["enabled"] = list(ui["transit_types"])
    transports_cfg["enabled_line_ids"] = ui.get("transit_line_ids")
    map_options = ui.get("map_transport") if job_kind != "transit" and "metro" in layers else None
    if map_options is not None:
        _configure_transport(s, map_options["types"], map_options, map_options["stations"])
    else:
        transports_cfg.setdefault("station", {}).update(station_merge_options({}))
    for name in layers:
        cls = _CLASS_BY_KEY[name]
        if cls is WaterLayer:
            renderer.add_layer(WaterLayer(
                upscale=4, smooth_iters=6, rdp_epsilon=3.0, min_area=45))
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
            zoom=edge / 4096.0, detail_mode="detailed",
            base_layers=selected_layers,
        )
    else:
        renderer.render_job = build_render_job(
            job_kind, layers=selected_layers,
            width=canvas_w, height=canvas_h,
            zoom=edge / 4096.0, detail_mode="detailed",
        )
    from . import pixel_sizes
    scale = ui.get('elementScale', 1.0)
    pixel_sizes.prepare_style(s, scale)
    renderer.render_job.derive_params['elementScale'] = scale
    return renderer


def _apply_poi_display_settings(cfg: dict, ui: dict) -> None:
    cfg["show_decorative_pois"] = ui.get("show_decorative_pois", True)
    if ui.get("poi_text_only"):
        cfg["text_only"] = True
    # 城市专属设施选择属于对象排除规则，独立于配置的展示方式。
    cfg["facility_selection"] = copy.deepcopy(ui.get("facility_poi_overrides", {}))
    # 普通成图和交通叠加层共用图标、名称开关，由任务快照决定可见性。
    cfg["show_name"] = True
    cfg["name_filters"] = {"player": True, "important": True}
    for owner in ("building", "transit"):
        cfg.setdefault(owner, {}).update(enabled=True, show_name=True)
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


def _configure_transport(style, types, opts, stations):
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
        # 基础图与交通叠加层共用任务快照，仅在当前样式内覆盖交通选项。
        poi_cfg["visibility_snapshot"] = {
            "icons": visibility["icons"] if poi_cfg.get("text_only") else {**visibility["icons"], "transit": bool(opts.get("facilities_enabled", True))},
            "names": {**visibility["names"], "transit": opts.get("station_name_placement", "icon") == "icon"},
        }
    facility = poi_cfg.setdefault("transit", {})
    if "facility_icon_size" in opts:
        facility["icon_size"] = opts["facility_icon_size"]
    if "station_name_size" in opts:
        facility["transit_name_size"] = opts["station_name_size"]
    if "line_ids" in opts:
        raw_ids = opts["line_ids"]
        cfg["enabled_line_ids"] = None if raw_ids is None else [int(value) for value in raw_ids]
    cfg["lines_visible"] = bool((opts.get("layers") or {}).get("lines", True))
    cfg["line_color_mode"] = opts.get("line_color_mode", "game")
    cfg["auto_color"] = False
    station_cfg = dict(cfg.get("station") or {})
    station_cfg["enabled"] = bool(stations) and bool(opts.get("stations", True))
    station_cfg["min_zoom"] = 0.0
    if "station_diameter" in opts:
        station_cfg["diameter"] = opts["station_diameter"]
    station_cfg.update(station_merge_options(opts))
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
    opts: dict | None = None,
) -> Renderer:
    from . import pixel_sizes
    canvas_w, canvas_h = size_pair(render_size)
    edge = max(canvas_w, canvas_h)
    opts = opts or {}
    s = _load_ui_style(ui, style)
    _configure_transport(s, types, opts, stations)
    s.data["poi_icons"]["enabled"] = True
    _apply_poi_display_settings(s.data["poi_icons"], ui)
    renderer = Renderer(
        s, width=canvas_w, height=canvas_h, rotation=ui["rotation"])
    renderer.parallel_workers = 0
    renderer.memory_friendly = True
    renderer.transparent = True
    _add_transport_overlay(renderer)
    _base_job, overlay_job = build_transit_jobs(
        width=canvas_w, height=canvas_h,
        zoom=edge / 4096.0,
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


def _resolve_region(job, mapdata):
    region = job.get("region")
    if job.get("region_policy"):
        policy = RegionPolicy.from_dict(job["region_policy"])
        region, _ = pick_region_for_policy(mapdata, policy)
    if job.get("output_size"):
        return region, size_pair(job["output_size"])
    return region, output_dimensions(region, job["size"], job["ui"]["rotation"])


def run_render_task(
    job: dict,
    *,
    session: DocumentSession,
    progress: Callable[[float, str], None] | None = None,
    growth_index=None,
    check_cancel=lambda: None,
) -> dict:
    from .progress import StageTimer

    timer = StageTimer()
    check_cancel()
    document = session.document
    growth_frame = None
    if job.get("growthStage", 100) < 100:
        from .city_growth import GROWTH_LAYERS, GrowthIndex
        if growth_index is None:
            growth_index = GrowthIndex.for_session(session)
            job = {**job, "layers": [layer for layer in job["layers"] if layer in GROWTH_LAYERS]}
        growth_frame = growth_index, job["growthStage"]
    elif job.get("satellite_composite_path"):
        document._satellite_composite = Path(job["satellite_composite_path"]).read_bytes()
    if job.get("growthStage", 100) == 100 and job.get("satellite_filtered_path"):
        document._satellite_filtered = (tuple(job["satellite_filter_key"]),
                                        Path(job["satellite_filtered_path"]).read_bytes())
    timer.start("resolve_region")
    mapdata = session._legacy_view()
    if mapdata.traffic is not None:
        document.traffic = mapdata.traffic
    region, canvas_size = _resolve_region(job, mapdata)
    timer.end("resolve_region")

    timer.start("build_renderer")
    renderer = _build_normal_renderer(
        job["ui"], job["style"], job["layers"], canvas_size,
        job_kind=job.get("job_kind", "normal"),
    )
    renderer.growth_frame = growth_frame
    renderer.cancel_check = check_cancel
    renderer.preview_callback = None if job.get("final_png") else getattr(progress, "preview", None)
    timer.end("build_renderer")
    timer.start("render.layers")
    check_cancel()
    image = renderer.render(
        document,
        progress=progress,
        region=region,
        aa_downsample=2 if job.get("aa") else 1,
        session=session,
    )
    timer.end("render.layers")
    check_cancel()
    stats = dict(renderer.last_stats)
    timer.merge_into(stats)
    return {"image": image, "stats": stats}


class TransitSelectionError(ValueError):
    """路线选择不满足渲染要求，可直接向用户展示。"""


def write_growth_gif(job, target, *, session, progress, check_cancel):
    from .city_growth import GROWTH_LAYERS, GrowthIndex

    growth_index = GrowthIndex.for_session(session)
    start, end, duration_ms = job["growthPlayback"]
    stages = (*range(start, end, 5), end)
    job = {**job, "layers": [layer for layer in job["layers"] if layer in GROWTH_LAYERS]}
    frames = []

    def render(stage, index):
        progress(0.9 * index / len(stages), f"GIF · {index + 1}/{len(stages)}")
        return run_render_task({**job, "growthStage": stage}, session=session,
                               growth_index=growth_index, check_cancel=check_cancel)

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
                return image.quantize(palette=palette, dither=Image.Dither.NONE)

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
                                      job_kind="transit")
    image = renderer.render(document, progress=progress, region=region,
                            aa_downsample=aa_rate, session=session)
    ordinary_mode = str(opts.get("ordinary_pois", "hidden"))
    ordinary_image = None
    if ordinary_mode in {"dim", "visible"}:
        ordinary_ui = {**ui, "poi_transit": False, "poi_building": True,
                       "text_enabled": True, "poi_names": True}
        ordinary = _build_normal_renderer(ordinary_ui, style, ["poi"], canvas_size,
                                           "normal", poi_sublayer="building")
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
    from .interchanges import render_interchange_request, render_interchange_tiles

    def render_region(region, edge):
        check_cancel()
        tile = {**job, "kind": "normal", "region": region, "output_size": (edge, edge)}
        return run_render_task(tile, session=session, check_cancel=check_cancel)["image"]

    check_cancel()
    if "interchanges" in job:
        image, items = render_interchange_tiles(job["interchanges"], render_region, job["request"], progress)
    else:
        image, items = render_interchange_request(session._legacy_view(), render_region, job["request"],
                                                 progress=progress)
    if image is None:
        raise ValueError(tr("gui.error.no_interchange"))
    return {"image": image, "stats": {"interchanges": len(items)}}


def run_transit_task(
    job: dict,
    *,
    session: DocumentSession,
    progress: Callable | None = None,
) -> dict:
    """公共交通图由底图和透明线路图层合成。"""
    ui = job["ui"]
    style = job["style"]
    types = list(job["types"])
    opts = job["opts"] or {}
    if opts.get("pure") or opts.get("abstract"):
        raise ValueError("原生地铁 PNG 已退役，请使用 RMP 工程编辑器")
    layers = list(job["layers"])
    aa_rate = int(job.get("aa") or 1)
    watermark_text = job.get("watermark_text")

    def p_render(pct: float, msg: str, stage=None) -> None:
        if progress is not None:
            progress(pct * 0.85, msg, stage)

    def p_transit(pct: float, msg: str, stage=None) -> None:
        if progress is not None:
            progress(0.85 + pct * 0.12, msg, stage)

    p_render.supports_stage_progress = True
    p_transit.supports_stage_progress = True

    document = session.document
    mapdata = session._legacy_view()
    present_types = {
        transit.normalize_type(item.type) for item in mapdata.transports
    }
    types = [item for item in types if item in present_types]
    # 空选择只绘制底图；有选择但文档中没有对应交通数据时报告错误。
    if job["types"] and not types and opts.get("line_ids") != []:
        raise ValueError(tr("gui.transit.no_transport"))
    if mapdata.traffic is not None:
        document.traffic = mapdata.traffic

    region, canvas_size = _resolve_region(job, mapdata)
    img, r_base = _render_transit_base(job, document, session, canvas_size, region,
                                      progress=p_render)
    stats = dict(r_base.last_stats)
    # 空线路选择仍允许没有服务线路的设施。
    r_tr = _build_transit_renderer(
        ui, style, types, canvas_size,
        stations=bool(opts["stations"]), opts=opts)
    img_tr = r_tr.render(document, region=region, aa_downsample=aa_rate,
                         progress=p_transit, session=session)
    img = img.convert("RGBA")
    img.alpha_composite(img_tr)
    img = img.convert("RGB")
    stats["transit_overlay"] = r_tr.last_stats.get("transport", 0)

    if "watermark" in layers:
        WatermarkLayer.draw_on_image(
            img, r_tr.style, mapdata,
            custom_text=watermark_text,
        )
    return {"image": img, "stats": stats}
