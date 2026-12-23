"""从冻结文档生成 RMP 编辑草稿；不创建画布或调用图片排版。"""
from __future__ import annotations

from copy import deepcopy
from statistics import median
from shapely.geometry import mapping

from . import transit
from ._paths import resource_dir
from .cmm import DocumentSession
from .metro_edit import CompiledEdits, EditIssue, MetroEditDocument
from .metro_features import recommended_metro_output_size, metro_content_canvas_size
from .rmp_river import apply_river_layout
from .schematic_water import layout_and_water
from .i18n import tr
from .style import load_metro_style
from .transit_context import build_transit_view
from .view_settings import station_merge_options


class RmpSelectionError(ValueError):
    """生成工程需要至少一条明确选择的线路。"""


class RmpCancelled(RuntimeError):
    pass


def generate_rmp(document, options, *, session=None, progress=None, cancelled=None):
    """返回站点、线路链、水域、设施和诊断；样式由编辑器注册表初始化。"""
    def check():
        if cancelled is not None and cancelled():
            raise RmpCancelled("RMP 生成已取消")

    def report(fraction, message):
        check()
        if progress is not None:
            progress(fraction, message)

    report(0, tr("gui.rmp.progress.model"))
    session = session if session is not None else DocumentSession(document)
    cfg = deepcopy(load_metro_style(str(resource_dir("styles"))).data["transports"])
    enabled = transit.resolve_enabled(options.get("types", cfg["enabled"]))
    cfg["enabled_line_ids"] = options.get("line_ids")
    cfg["auto_color"] = False
    cfg.pop("palette", None)
    st_cfg = cfg["station"]
    st_cfg.update(station_merge_options(options))
    st_cfg["facilities"]["enabled"] = bool(options.get("facilities_enabled", True))
    model = build_transit_view(document, cfg, enabled, facilities=True, session=session)
    lines = model.lines
    if not lines:
        raise RmpSelectionError(tr("gui.transit.no_lines_selected"))
    report(.15, tr("gui.rmp.progress.layout"))
    canvas = metro_content_canvas_size(document, enabled, recommended_metro_output_size(document, enabled))
    zoom = max(canvas) / 4096
    def size(value):
        return value.get("fixed", 0) + value.get("scaled", 0) * zoom if isinstance(value, dict) else float(value)

    edits = CompiledEdits()
    raw_edits = options.get("metro_edits")
    if isinstance(raw_edits, dict):
        try:
            edits = MetroEditDocument.from_dict(raw_edits).for_map(document).compile(model.stations, lines)
        except (KeyError, TypeError, ValueError) as exc:
            # 可选编辑覆盖失效时保留基础布局，并将原始问题交给编辑器。
            edits.issues.append(EditIssue("edit_document_invalid", str(exc), severity="error"))
    schematic = cfg["schematic"]
    adaptive = schematic["adaptive"]
    scale_options = options.get("schematic_options") or {}
    widths = [max(size((cfg.get("types", {}).get(transit.type_def(line.kind).key) or {}).get(
        "width", cfg["width"])) * cfg.get("transit_view", {}).get("width_scale", 1.7),
        2 if transit.type_def(line.kind).track_flag else 1.5) for line in lines]
    layout, water, water_report = layout_and_water(
        session, model, check=check,
        water_smoothing=float(options.get("water_smoothing", cfg["schematic_water"]["smoothing"])),
        line_width_pixels=median(widths), canvas=canvas, rotation=0,
        spacing=float(options.get("spacing", schematic["spacing"])),
        adaptive_scale=bool(scale_options.get("adaptive_scale", True)),
        adaptive_strength=float(scale_options.get("adaptive_strength", .85)),
        adaptive_max_expand=adaptive["max_expand"],
        adaptive_dense_threshold=adaptive["dense_threshold"],
        station_grid_overrides=edits.station_cells,
        line_loop_overrides=edits.line_loops)
    report(.85, tr("gui.rmp.progress.facilities"))
    stations, facilities = [], []
    facility_cfg = st_cfg["facilities"]
    canvas_scale = max(min(canvas) / 1024, .5)
    offset = max(round(size(facility_cfg["offset"]) * canvas_scale), 7)
    for station in model.stations:
        if station.id not in layout.node_grid:
            continue
        x, y = layout.to_px(*layout.node_grid[station.id])
        station_type = edits.station_types.get(station.id)
        transfer = station_type == "interchange" or (station_type not in {"normal", "terminal"}
                    and len(station.serving_group_ids) >= 2)
        stations.append({"id": str(station.id), "x": x, "y": y, "name": station.name.text.strip(),
                         "name_source": station.name.source, "transfer": transfer})
        if station.facilities:
            facility = station.facilities[0]
            facilities.append({"station_id": str(station.id), "kind": facility.kind.value.lower(),
                               "x": int(x + offset), "y": int(y - offset), "name": facility.name.text})
    display_water = bool(options.get("schematic_water", True)) and water is not None and not water.is_empty
    out_lines = [{"source_line_id": line.id, "source_name": line.name,
                  "source_color": line.user_color,
                  "chains": [[str(ident) for ident in chain] for chain in layout.source_chains[line.id]]}
                 for line in lines if line.id not in layout.route_alias and layout.source_chains.get(line.id)]
    river_extra = {}
    if not edits.station_cells:
        river = apply_river_layout(
            session, model, layout, water, stations, facilities,
            display_water=display_water, check=check,
        )
        if river is not None:
            stations, out_lines, water, facilities, river_extra = river
            display_water = bool(options.get("schematic_water", True)) and water is not None and not water.is_empty
    result = {
        "stations": stations,
        "lines": out_lines,
        "water": mapping(water) if display_water else None, "facilities": facilities,
        **river_extra,
        "diagnostics": {
            "mode": layout.fallback_strategy, "failures": list(layout.layout_failures),
            "needs_visual_adjustment": layout.needs_visual_adjustment or layout.fallback_strategy != "requested",
            "model_issues": list(model.issues), "placement": dict(layout.placement_metrics),
            "source_chains": layout.source_chains, "station_positions": dict(layout.node_grid),
            "station_types": dict(edits.station_types),
            "edit_issues": [issue.to_dict() for issue in edits.issues],
            "water": {**water_report, "displayed": display_water},
        },
    }
    report(1, tr("gui.rmp.progress.ready"))
    return result
