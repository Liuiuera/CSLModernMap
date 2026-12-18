"""普通交通绘制与示意工程共用的交通模型输入。"""
from .cmm import GroupingParams, JobParams, StationMergeParams
from .cmm import DocumentSession, MapDocument
from .services.transit import build_transit_model
from .services.transit.color import hex_palette
from .view_settings import station_merge_options


def transit_job_params(cfg, enabled, line_ids, *, merge, auto_color):
    """预览、网页与栅格输出使用同一份线路筛选、分组和并站参数。"""
    st_cfg = cfg.get("station") or {}
    gcfg = cfg.get("grouping") or {}
    station_params = StationMergeParams(
        **merge,
        merge_bus_tram=bool(st_cfg.get("merge_bus_tram", True)),
        merge_train_metro=bool(st_cfg.get("merge_train_metro", False)),
    )
    grouping_params = GroupingParams(
        by_name=bool(gcfg.get("by_name", True)),
        sequence_fallback=bool(gcfg.get("sequence_fallback", True)),
        share_ratio=float(gcfg.get("share_ratio") or 0.0),
        merge_partial_overlap=bool(
            gcfg.get("merge_partial_overlap", True)),
        share_corridors=bool(gcfg.get("share_corridors", False)),
    )
    return JobParams(
        enabled_types=enabled, enabled_line_ids=line_ids, view_all=enabled is None,
        auto_color=auto_color, palette=tuple(hex_palette(cfg.get("palette") or ())),
        station_merge=station_params, grouping=grouping_params,
    )


def build_transit_view(mapdata: MapDocument, cfg: dict, enabled: list, *, facilities=False, session=None):
    st_cfg = cfg.get("station") or {}
    params = transit_job_params(
        cfg, enabled, cfg.get("enabled_line_ids", cfg.get("line_ids")),
        merge=station_merge_options(st_cfg), auto_color=bool(cfg.get("auto_color", False)))
    # None 启用地图旁自动发现，显式路径原样传递，False 则关闭。
    station_fix = st_cfg.get("sidecar", st_cfg.get("station_fix"))
    facility_cfg = st_cfg.get("facilities") or {}
    with_facilities = facilities and facility_cfg.get("enabled", True)
    if session is not None and station_fix is None and not with_facilities:
        return session.transit_model(params)
    return build_transit_model(mapdata, params, station_fix=station_fix, session=session,
                               facilities=with_facilities, facility_options=facility_cfg)


def build_transit_context(mapdata: MapDocument, cfg: dict, enabled: list, *, facilities=False, session=None):
    """绘制端才需要逐线解析世界坐标几何。"""
    if session is None:
        session = DocumentSession(mapdata)
    model = build_transit_view(mapdata, cfg, enabled, facilities=facilities, session=session)
    geometry_cache = {}
    geometries = {
        line.id: session.route_geometry(line, geometry_cache)
        for line in model.lines
    }
    return model, geometries
