"""普通交通绘制与示意工程共用的交通模型输入。"""
from .cmm import GroupingParams, JobParams, StationMergeParams
from .data import MapData
from .services.transit import build_transit_model, match_facilities, resolve_route_geometry
from .services.transit.color import hex_palette
from .view_settings import station_merge_options


def build_transit_view(mapdata: MapData, cfg: dict, enabled: list, *, facilities=False, session=None):
    """构建当前渲染共用的交通视图；源 MapData 保持兼容输入，后续消费只读取 T02 派生模型。"""
    st_cfg = cfg.get("station") or {}
    gcfg = cfg.get("grouping") or {}
    station_params = StationMergeParams(
        **station_merge_options(st_cfg),
        merge_bus_tram=bool(st_cfg.get("merge_bus_tram", True)),
        merge_train_metro=bool(st_cfg.get("merge_train_metro", False)),
    )
    grouping_params = GroupingParams(
        by_name=bool(gcfg.get("by_name", True)),
        sequence_fallback=bool(gcfg.get("sequence_fallback", True)),
        share_ratio=float(gcfg.get("share_ratio", 0.0)),
        merge_partial_overlap=bool(
            gcfg.get("merge_partial_overlap", True)),
        share_corridors=bool(gcfg.get("share_corridors", False)),
    )
    palette = tuple(hex_palette(cfg.get("palette") or ()))
    line_selection = cfg.get(
        "enabled_line_ids", cfg.get("line_ids"))
    params = JobParams(
        enabled_types=tuple(enabled),
        enabled_line_ids=(
            None if line_selection is None
            else tuple(line_selection or ())),
        view_all=False,
        auto_color=bool(cfg.get("auto_color", False)),
        palette=palette,
        station_merge=station_params,
        grouping=grouping_params,
    )
    # None 启用地图旁自动发现，显式路径原样传递，False 则关闭。
    station_fix = st_cfg.get("sidecar", st_cfg.get("station_fix"))
    facility_cfg = st_cfg.get("facilities") or {}
    with_facilities = facilities and facility_cfg.get("enabled", True)
    if session is not None and station_fix is None and not with_facilities:
        model = session.transit_model(params)
    else:
        model = build_transit_model(mapdata, params, station_fix=station_fix, facilities=with_facilities)
    if with_facilities and model.stations:
        # 可见子集按用户距离重新匹配，未命中者保留全网的基础关联。
        facility_map = match_facilities(
            mapdata, model.stations,
            distances=facility_cfg.get("distances") or {},
            merge_distances=facility_cfg.get("merge_distances") or {},
        )
        for station in model.stations:
            link = facility_map.get(str(station.id))
            if link is not None:
                station.facilities = [link]

    raw_by_id = model.source_lines
    render_lines = tuple(
        raw_by_id[line.id] for line in model.lines if line.id in raw_by_id
    )
    return model, render_lines


def build_transit_context(mapdata: MapData, cfg: dict, enabled: list, *, facilities=False, session=None):
    """绘制端才需要逐线解析世界坐标几何。"""
    model, render_lines = build_transit_view(mapdata, cfg, enabled, facilities=facilities, session=session)
    raw_by_id = model.source_lines
    geometry_cache = {}
    geometries = {
        line.id: resolve_route_geometry(
            mapdata, raw_by_id[line.id], line.kind, cache=geometry_cache)
        for line in model.lines if line.id in raw_by_id
    }
    return model, render_lines, geometries
