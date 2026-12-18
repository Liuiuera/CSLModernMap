"""构建完整的交通线路附属模型。"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from collections.abc import Mapping

from ...cmm import (
    Direction,
    JobParams,
    Route,
    TransitKind,
    TransitModel,
    normalize_transit_kind,
)
from ...services.station import (
    StationSidecar,
    StationSidecarError,
    apply_station_fixes,
    group_stations,
    load_station_sidecar_if_present,
    merge_params_with_sidecar,
    validate_station_sidecar,
)
from .color import resolve_auto_colors
from .facility import match_facilities
from .geometry import resolve_route_geometry
from .grouping import build_line_groups, group_index, normalize_transit
from .name import resolve_station_names, resolve_stop_names
from .visibility import build_visibility
from .topology import build_physical_topologies


@dataclass(frozen=True)
class TransitSelection:
    """定义渲染消费方共用的标准线路和类型选择；None 表示未筛选，空元组表示明确未选中任何项。"""

    types: tuple[TransitKind, ...] | None = None
    line_ids: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        if self.types is not None:
            normalized = []
            for value in self.types:
                kind = normalize_transit_kind(value)
                if kind is not TransitKind.OTHER and kind not in normalized:
                    normalized.append(kind)
            object.__setattr__(self, "types", tuple(normalized))
        if self.line_ids is not None:
            object.__setattr__(
                self, "line_ids",
                tuple(dict.fromkeys(int(value) for value in self.line_ids)),
            )

    def to_dict(self) -> dict:
        return {
            "types": (None if self.types is None
                      else [item.value for item in self.types]),
            "line_ids": (None if self.line_ids is None
                         else list(self.line_ids)),
        }

    def to_job_params(self, **overrides) -> JobParams:
        """构造 CMM 参数时保留 None 与空值的区别。"""
        values = {
            "enabled_types": self.types,
            "enabled_line_ids": self.line_ids,
            "view_all": True,
        }
        values.update(overrides)
        return JobParams(**values)


def _route_id(group_id: int, line_id: int, direction: Direction) -> int:
    token = f"{group_id}:{line_id}:{direction.value}"
    return int(hashlib.sha1(token.encode("utf-8")).hexdigest()[:14], 16)


def build_transit_model(
    mapdata,
    job_params: JobParams | None = None,
    station_fix=None,
    *,
    name_index=None,
    name_index_factory=None,
    facilities=True,
    facility_options=None,
) -> TransitModel:
    """纯函数式规范化 MapDocument 并推导线路、路线、站点、颜色和细节等级，不修改源数据或渲染缓存。"""
    params = job_params or JobParams()
    from .native import station_constraints, migrate_sidecar
    cs2 = mapdata.metadata.origin.game.casefold() == "cs2"
    normalized = normalize_transit(mapdata)
    enabled = set(params.normalized_enabled([line.kind for line in normalized.lines]))
    allowed = None if params.enabled_line_ids is None else set(params.enabled_line_ids)
    selected_ids = {line.id for line in normalized.lines
                    if line.kind in enabled and (allowed is None or line.id in allowed)}
    named_stops = resolve_stop_names(mapdata, normalized.stops, name_index=name_index,
                                     name_index_factory=name_index_factory)
    # CS2 线路分组按站点序列比较。先确定成员，服务组 ID 在确定线路组后再填。
    stations = None
    if cs2 and params.grouping.sequence_fallback:
        initial_merge = station_constraints(named_stops, params.station_merge)
        stations = group_stations(named_stops, None, initial_merge)
    groups = build_line_groups(mapdata, normalized, params, stations=stations)
    group_of = group_index(groups)
    named_stops = tuple(replace(
        stop,
        serving_group_ids=tuple(dict.fromkeys(
            group_of[line_id].id for line_id in stop.serving_line_ids
            if line_id in group_of
        )),
    ) for stop in named_stops)
    stop_by_key = {item.stop_key: item for item in named_stops}

    source_map = mapdata.metadata.source_path
    sidecar = station_fix
    if not isinstance(sidecar, (StationSidecar, Mapping)) and sidecar is not False:
        sidecar = load_station_sidecar_if_present(source_map, sidecar)
    elif isinstance(sidecar, Mapping):
        from ...services.station import parse_station_sidecar
        sidecar = parse_station_sidecar(sidecar)
    sidecar_issues = []
    if sidecar is not None and sidecar is not False and cs2:
        try:
            sidecar = migrate_sidecar(sidecar, named_stops, source_map)
        except StationSidecarError as exc:
            sidecar_issues.append(str(exc))
            sidecar = None
    if sidecar is not None and sidecar is not False:
        validate_station_sidecar(
            sidecar,
            named_stops,
            (group.id for group in groups),
            strict=True,
        )
        params = replace(
            params,
            station_merge=merge_params_with_sidecar(
                params.station_merge, sidecar
            ),
        )

    if stations is not None and (sidecar is None or sidecar is False):
        params = replace(params, station_merge=initial_merge)
        for station in stations:
            station.serving_group_ids = list(dict.fromkeys(
                group_of[line_id].id for line_id in station.serving_line_ids
            ))
    else:
        if cs2:
            params = replace(params, station_merge=station_constraints(named_stops, params.station_merge))
        stations = group_stations(named_stops, group_of, params.station_merge)
    stations, physical_topologies, physical_legs, topology_issues = build_physical_topologies(
        mapdata, normalized.lines, named_stops, stations, group_of, params.station_merge)
    stations = resolve_station_names(mapdata, stations, named_stops, names_resolved=True)
    if sidecar is not None and sidecar is not False:
        applied = apply_station_fixes(
            stations, sidecar, strict=True, return_issues=True
        )
        stations = applied.stations
        sidecar_issues.extend(applied.issues)

    visible_groups = []
    for group in groups:
        members = [line for line in group.members if line.id in selected_ids]
        if members:
            visible_groups.append(replace(group, primary=members[0], aliases=tuple(members[1:]),
                                          overlay_ids=group.overlay_ids.intersection(selected_ids)))
    groups = tuple(visible_groups)
    derived_routes: list[Route] = []
    if cs2:
        derived_routes = [replace(route, group_id=group_of[route.line_id].id)
                          for route in normalized.routes if route.line_id in selected_ids]
    else:
        routes_by_line = {route.line_id: route for route in normalized.routes}
        geometry_cache: dict = {}
        for group in groups:
            primary_route = routes_by_line.get(group.primary.id)
            if primary_route is None:
                continue
            loop = physical_topologies[group.primary.id].kind == "cycle"
            primary_geometry = resolve_route_geometry(
                mapdata, group.primary, cache=geometry_cache)
            if loop:
                derived_routes.append(replace(
                    primary_route,
                    id=_route_id(group.id, group.primary.id, Direction.LOOP),
                    direction=Direction.LOOP,
                    is_closed=True,
                    geometry_kind=primary_geometry.kind,
                    path_segment_ids=list(primary_geometry.path_segment_ids),
                    group_id=group.id,
                ))
                continue
            for index, line in enumerate(group.members):
                source_route = routes_by_line.get(line.id, primary_route)
                derived_routes.append(replace(
                    source_route,
                    id=_route_id(group.id, line.id,
                                Direction.OUTBOUND if index == 0 else Direction.INBOUND),
                    direction=(Direction.OUTBOUND if index == 0 else Direction.INBOUND),
                    geometry_kind=primary_geometry.kind,
                    path_segment_ids=list(primary_geometry.path_segment_ids),
                    group_id=group.id,
                ))

    auto_colors = resolve_auto_colors(normalized.lines, groups, named_stops, params)
    visibility = build_visibility(params, [line.kind for line in normalized.lines])
    visible_group_ids = {group.id for group in groups}
    visible_stations = []
    for station in stations:
        if selected_ids.isdisjoint(station.serving_line_ids):
            continue
        members = [key for key in station.member_stop_keys
                   if not selected_ids.isdisjoint(stop_by_key[key].serving_line_ids)]
        visible_stations.append(replace(
            station,
            member_stop_keys=members,
            member_stop_ids=[stop_by_key[key].id for key in members],
            serving_line_ids=[ident for ident in station.serving_line_ids if ident in selected_ids],
            serving_group_ids=[ident for ident in station.serving_group_ids if ident in visible_group_ids],
        ))
    if facilities and visible_stations:
        links = match_facilities(mapdata, stations, visible=visible_stations, options=facility_options)
        for station in visible_stations:
            link = links.get(str(station.id))
            if link is not None:
                station.facilities = [link]
    return TransitModel(
        job_params=params,
        lines=tuple(line for line in normalized.lines if line.id in selected_ids),
        groups=groups,
        routes=tuple(derived_routes),
        stops=tuple(replace(stop, serving_line_ids=[ident for ident in stop.serving_line_ids if ident in selected_ids])
                    for stop in named_stops if selected_ids.intersection(stop.serving_line_ids)),
        stations=tuple(visible_stations),
        group_of=group_index(groups),
        auto_colors=auto_colors,
        visibility=visibility,
        issues=(*tuple(str(issue) for issue in sidecar_issues),
                *(issue for issue in topology_issues if any(
                    issue.startswith((f"Line {ident}:", f"Line {ident},")) for ident in selected_ids))),
        physical_topologies={ident: value for ident, value in physical_topologies.items() if ident in selected_ids},
        physical_legs={ident: value for ident, value in physical_legs.items() if ident in selected_ids},
        station_fix_applied=bool(
            isinstance(sidecar, StationSidecar) and sidecar.edits
        ),
    )
