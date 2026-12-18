"""普通交通绘制与示意工程共用的交通模型输入。"""
from .cmm import GroupingParams, JobParams, StationMergeParams
from .cmm import MapDocument
from .services.transit import build_transit_model, resolve_route_geometry
from .services.transit.color import hex_palette
from .view_settings import station_merge_options


def build_transit_view(mapdata: MapDocument, cfg: dict, enabled: list, *, facilities=False, session=None):
    """构建当前渲染共用的交通视图。"""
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
        return session.transit_model(params)
    return build_transit_model(mapdata, params, station_fix=station_fix,
                               facilities=with_facilities, facility_options=facility_cfg)


def build_transit_context(mapdata: MapDocument, cfg: dict, enabled: list, *, facilities=False, session=None):
    """绘制端才需要逐线解析世界坐标几何。"""
    model = build_transit_view(mapdata, cfg, enabled, facilities=facilities, session=session)
    geometry_cache = {}
    geometries = {
        line.id: resolve_route_geometry(
            mapdata, line, cache=geometry_cache)
        for line in model.lines
    }
    return model, geometries
