"""从地图数据纯函数式生成 POI 目录。"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Iterable, Mapping, Sequence

from ...cmm import DisplayName, JobParams as TransitJobParams, ObjectRef, POI, SemanticLevel, Vec3
from ...building_names import is_unresolved_building_name
from ..transit import build_transit_model
from ..transit.name import resolve_stop_names
from .direct_mapping import GENERIC_BUILDING_ICON, document_warnings, entry_key, game_for, load_mapping
from .decorative import DECORATIVE_POI_KINDS
from .merge import MergeProfile, merge, strong_name_key
from .model import POIJobParams, PoiCatalog
from .identity import resolve_identities
from .block_geometry import BlockGeometry
from .facility import FacilityGroupCatalog, build_facility_groups, _building_display_name, _building_points


FORMAL_SOURCES = frozenset({"building", "stop", "park"})
CATALOG_SOURCES = frozenset({*FORMAL_SOURCES, "traffic_light", "highway_gate"})
GENERIC_BUILDING_KIND = "other"
DEFAULT_PRIORITY = 50


def _value_text(value: Any) -> str:
    return str(value or "").strip()


def _kind_value(value: Any) -> str:
    return _value_text(getattr(value, "value", value)).casefold()


def _source_id(value: Any) -> int:
    try:
        return int(getattr(value, "id", value))
    except (TypeError, ValueError):
        return 0


def _point_xy(value: Any) -> tuple[float, float]:
    return float(getattr(value, "x", 0.0)), float(getattr(value, "z", 0.0))


def _center(points: Sequence[Any], *, fallback: Any | None = None) -> Vec3:
    if points:
        xs = [float(getattr(item, "x", 0.0)) for item in points]
        zs = [float(getattr(item, "z", 0.0)) for item in points]
        ys = [float(getattr(item, "y", 0.0)) for item in points]
        return Vec3(sum(xs) / len(xs), sum(ys) / len(ys), sum(zs) / len(zs))
    if fallback is not None:
        x, z = _point_xy(fallback)
        return Vec3(x, float(getattr(fallback, "y", 0.0)), z)
    return Vec3(0.0, 0.0, 0.0)


def _explicit_name(value: Any) -> str:
    if isinstance(value, DisplayName):
        return value.text.strip()
    return _value_text(value)


def _resolve_name(
    explicit: Any,
) -> DisplayName:
    explicit_text = _explicit_name(explicit)
    if explicit_text:
        if isinstance(explicit, DisplayName):
            return explicit
        return DisplayName(explicit_text, "custom")
    return DisplayName()


def _priority(kind: str, params: POIJobParams) -> int:
    raw = params.priority_overrides.get(kind)
    if raw is None:
        return DEFAULT_PRIORITY
    if isinstance(raw, Mapping):
        if "absolute" in raw:
            return int(raw["absolute"])
        if "value" in raw and str(raw.get("mode", "delta")).casefold() in {"absolute", "abs"}:
            return int(raw["value"])
        raw = raw.get("delta", raw.get("value", 0))
    return DEFAULT_PRIORITY + int(raw)


def _overrides_for(kind: str, params: POIJobParams) -> tuple[bool, float, bool, bool]:
    enabled = same_name = same_icon = True
    distance = 48.0
    raw = params.dedupe_overrides.get(kind)
    if isinstance(raw, Mapping):
        enabled = bool(raw.get("enabled", raw.get("merge_enabled", enabled)))
        distance = float(raw.get("distance_m", raw.get("distance", raw.get("merge_distance", distance))))
        same_name = bool(raw.get("same_name", same_name))
        same_icon = bool(raw.get("same_icon", same_icon))
    elif raw is not None:
        distance = float(raw)
    return enabled, max(distance, 0.0), same_name, same_icon


def _allowed(params: POIJobParams, source_kind: str) -> bool:
    if params.scope == "transit":
        return source_kind == "stop"
    return source_kind in CATALOG_SOURCES or source_kind == "custom"


def _make_poi(
    params: POIJobParams,
    *,
    poi_id: str,
    kind: str,
    source_kind: str,
    source_id: int,
    anchor: Vec3,
    explicit_name: Any = "",
    derived_from: Sequence[str] = (),
    priority: int | None = None,
    icon_key: str | None = None,
    semantic_level: str | SemanticLevel = SemanticLevel.BUILDING,
    group_id: str = "",
    parent_poi_id: str = "",
    area_id: int | None = None,
    min_zoom: float | None = None,
    source_raw: str = "",
) -> POI | None:
    if not _allowed(params, source_kind):
        return None
    resolved_name = _resolve_name(explicit_name)
    enabled, distance, same_name, same_icon = _overrides_for(kind, params)
    rule = "facility" if source_kind != "stop" else "stop"
    if source_kind == "stop":
        distance = 32.0
    dedupe_group = (
        f"{rule}:{int(distance)}m:kind+icon+name"
        if enabled and (same_name or same_icon)
        else ""
    )
    return POI(
        id=poi_id,
        kind=kind,
        category=kind,
        source=ObjectRef(source_kind, source_id),
        anchor=anchor,
        icon_key=icon_key or "",
        name=resolved_name,
        priority=_priority(kind, params) if priority is None else int(priority),
        min_zoom=(params.min_zoom_overrides.get(kind, 0.0)
                  if min_zoom is None else float(min_zoom)),
        draw_name=source_kind not in {"traffic_light", "highway_gate"} and bool(resolved_name.text),
        dedupe_group=dedupe_group,
        derived_from=list(derived_from) or [f"{source_kind}:{source_id}"],
        semantic_level=semantic_level,
        group_id=group_id,
        parent_poi_id=parent_poi_id,
        area_id=area_id,
        source_raw=source_raw,
    )


def _transport_stops(mapdata: Any, params: POIJobParams, *, session=None) -> tuple[Any, ...]:
    """按线路筛选，保留同一节点上不同站台的实体 ID 和用户名称。"""
    if not mapdata.stops:
        return ()
    transit_params = TransitJobParams(view_all=True, enabled_types=params.transit_types,
                                      enabled_line_ids=params.transit_line_ids)
    model = (session.transit_model(transit_params) if session is not None
             else build_transit_model(mapdata, transit_params, facilities=False))
    stops = model.stops
    if abs(params.station_name_distance_m - 90.0) > 1e-9:
        stops = resolve_stop_names(
            mapdata, stops, max_distance=params.station_name_distance_m,
            name_index_factory=session.station_name_index if session is not None else None)

    cs2 = game_for(mapdata) == "cs2"

    def key(stop):
        return (stop.id if cs2 else stop.network_node_id, stop.kind)

    resolved = {key(stop): stop for stop in stops}
    selected = {line.id for line in model.lines}
    enriched = []
    for native in mapdata.stops:
        stop = resolved.get(key(native))
        serving = native.serving_line_ids or (stop.serving_line_ids if stop else [])
        if serving:
            if selected.isdisjoint(serving):
                continue
        elif params.transit_line_ids is not None or params.transit_types is not None:
            continue
        name = stop.name if stop and not native.name.text.strip() else native.name
        enriched.append(replace(native, name=name, serving_line_ids=serving))
    return tuple(enriched)


def _collect_buildings(
    mapdata: Any, params: POIJobParams, facility_catalog: FacilityGroupCatalog,
) -> list[POI]:
    result: list[POI] = []
    game = game_for(mapdata)
    area_owners = {
        owner for park in mapdata.park_zones
        if (owner := getattr(park, "owner_building_id", None)) is not None
        and _source_id(park) in facility_catalog.zone_to_group
    }
    for building in mapdata.buildings:
        building_id = _source_id(building)
        group = facility_catalog.group_for_building(building_id)
        if building_id in area_owners:
            continue
        # 区域已代表主建筑时，明确的内部建筑仍保留各自 POI。
        if (group is not None
                and group.semantic_level is SemanticLevel.COMPOSITE_BUILDING
                and area_owners.intersection(group.root_building_ids)
                and group.parent_group_id):
            group = facility_catalog.by_id[group.parent_group_id]
        if (group is not None
                and group.semantic_level is SemanticLevel.COMPOSITE_BUILDING
                and building_id not in group.root_building_ids):
            continue
        name = _building_display_name(building)
        if game == "cs1" and is_unresolved_building_name(name.text, name.source):
            continue
        native_id = _value_text(getattr(building, "category_id", ""))
        kind = entry_key(game, native_id) if native_id else GENERIC_BUILDING_KIND
        points = _building_points(building)
        semantic_level = SemanticLevel.BUILDING
        group_id = ""
        parent_poi_id = ""
        area_id = facility_catalog.building_zone_id.get(building_id)
        min_zoom = None
        derived_from = (f"building:{building_id}",)
        if group is not None:
            group_id = group.id
            area_id = group.source_zone_id
            if group.semantic_level is SemanticLevel.COMPOSITE_BUILDING:
                derived_from = tuple(
                    f"building:{item}" for item in group.member_building_ids)
            if group.semantic_level is SemanticLevel.COMPOSITE_BUILDING:
                semantic_level = SemanticLevel.COMPOSITE_BUILDING
                parent_poi_id = group.parent_group_id
            elif group.semantic_level in {SemanticLevel.FACILITY, SemanticLevel.AREA}:
                parent_poi_id = group.id
            if parent_poi_id:
                min_zoom = max(
                    params.children_min_zoom,
                    params.min_zoom_overrides.get(kind, 0.0),
                )
        poi = _make_poi(
            params,
            poi_id=f"b:{building_id}:{kind}", kind=kind,
            source_kind="building", source_id=building_id,
            anchor=_center(points), explicit_name=name,
            derived_from=derived_from,
            semantic_level=semantic_level,
            group_id=group_id,
            parent_poi_id=parent_poi_id,
            area_id=area_id,
            icon_key=kind if native_id else GENERIC_BUILDING_ICON,
            min_zoom=min_zoom,
        )
        if poi is not None:
            poi.growth_kind = getattr(building, "growth_kind", "unknown")
            poi.growth_use = getattr(building, "growth_use", "")
            result.append(poi)
    return result


def _collect_stops(
    mapdata: Any, params: POIJobParams, *, session=None,
) -> list[POI]:
    by_source: dict[tuple[int, int | None, str], list[POI]] = {}
    for stop in _transport_stops(mapdata, params, session=session):
        stop_id = _source_id(stop)
        node_id = stop.network_node_id
        kind = _kind_value(stop.kind)
        anchor = stop.position
        poi = _make_poi(
            params,
            poi_id=f"s:{stop_id}:{kind}", kind=kind,
            source_kind="stop", source_id=stop_id, anchor=anchor,
            explicit_name=getattr(stop, "name", ""),
            derived_from=(f"stop:{stop_id}",),
            source_raw=_value_text(getattr(stop, "source_raw", "")),
            icon_key=entry_key(game_for(mapdata), "stop:" + _kind_value(getattr(stop, "kind", ""))),
        )
        if poi is None:
            continue
        poi.serving_line_ids = list(stop.serving_line_ids)
        # 网络节点只是空间锚点，不能当作源实体键；同节点的不同源标识仍需保留。
        # 若相同源标识有冲突的明确名称，仍须分别保留，避免有损投影抹掉名称保护。
        entity_key = (stop_id, node_id, kind)
        by_source.setdefault(entity_key, []).append(poi)

    result: list[POI] = []
    for candidates in by_source.values():
        named: dict[str, POI] = {}
        unnamed: list[POI] = []
        for poi in candidates:
            name_key = strong_name_key(poi)
            if name_key:
                previous = named.get(name_key)
                if previous is None or _representative_key(poi) < _representative_key(previous):
                    named[name_key] = poi
            else:
                unnamed.append(poi)
        if len(named) > 1:
            # 冲突的明确名称比同源身份的不完整重复记录更有证据力。
            result.extend(named.values())
        elif named:
            named_poi = next(iter(named.values()))
            result.append(min([named_poi, *unnamed], key=_representative_key))
        elif unnamed:
            result.append(min(unnamed, key=_representative_key))
    return list(sorted(result, key=lambda item: str(item.id)))


def _annotate_stop_groups(
    stops: Iterable[POI], facility_catalog: FacilityGroupCatalog,
    params: POIJobParams,
) -> list[POI]:
    result = []
    for poi in stops:
        group = facility_catalog.group_for_point(poi.anchor.x, poi.anchor.z)
        if group is not None:
            poi.area_id = group.source_zone_id
        result.append(poi)
    return result


def _park_type(park: Any) -> str:
    raw = _value_text(getattr(park, "ptype", ""))
    return (raw or _value_text(getattr(park, "source_raw", ""))
            or _kind_value(getattr(park, "zone_kind", "")))


def _park_name(park: Any) -> DisplayName:
    raw_name = getattr(park, "name", "")
    name = _value_text(getattr(raw_name, "text", raw_name))
    if not name or name.casefold().startswith("area_pattern"):
        return DisplayName()
    source = _value_text(getattr(raw_name, "source", ""))
    return DisplayName(name, source or "game")


def _collect_parks(
    mapdata: Any, params: POIJobParams, facility_catalog: FacilityGroupCatalog,
) -> list[POI]:
    result: list[POI] = []
    game = game_for(mapdata)
    for park in mapdata.park_zones:
        park_id = _source_id(park)
        owner_id = getattr(park, "owner_building_id", None)
        owner = mapdata.building(owner_id) if owner_id is not None else None
        group_id = facility_catalog.zone_to_group.get(park_id, "")
        group = facility_catalog.by_id.get(group_id)
        # CS2 SubArea 是主建筑的几何片段；按既有设施身份选主体，不受邻近合并开关影响。
        cs2_owned_area = game == "cs2" and owner_id is not None and group is not None
        if cs2_owned_area and park_id != group.source_zone_id:
            continue
        native_id = _value_text(getattr(owner, "category_id", ""))
        if game == "cs1":
            icon_key = entry_key(game, f"park:{_park_type(park)}")
        else:
            icon_key = entry_key(game, native_id) if native_id else ""
        kind = icon_key or _park_type(park)
        position = getattr(park, "position", None)
        if position is None:
            raise ValueError(f"功能区 {park_id} 缺少游戏默认名称位置，无法生成区域 POI。")
        poi = _make_poi(
            params,
            poi_id=f"p:{park_id}", kind=kind,
            source_kind="park", source_id=park_id,
            anchor=_center((), fallback=position), explicit_name=_park_name(park),
            semantic_level=SemanticLevel.AREA, area_id=park_id,
            source_raw=_park_type(park), icon_key=icon_key,
            group_id=group_id,
            parent_poi_id=group.parent_group_id if cs2_owned_area else "",
            derived_from=tuple(
                [f"park:{ident}" for ident in
                 (group.source_zone_ids if cs2_owned_area else (park_id,))]
                + ([f"building:{_source_id(owner)}"] if owner is not None else [])),
        )
        if poi is not None:
            result.append(poi)
    return result


def _collect_facility_parents(
    mapdata: Any, facility_catalog: FacilityGroupCatalog,
    params: POIJobParams,
) -> list[POI]:
    result: list[POI] = []
    parks = {_source_id(p): p for p in mapdata.park_zones}
    for group in facility_catalog.groups:
        zone_ids = tuple(group.source_zone_ids) or (
            (group.source_zone_id,) if group.source_zone_id is not None else ())
        is_area = any(zone_id in parks for zone_id in zone_ids)
        if is_area or group.semantic_level is not SemanticLevel.FACILITY:
            continue
        zone_id = int(group.source_zone_id or 0)
        owner_id = (int(group.id.rsplit(':', 1)[1])
                    if group.id.startswith('facility:building:') else None)
        owner = mapdata.building(owner_id) if owner_id is not None else None
        native_id = _value_text(getattr(owner, 'category_id', ''))
        icon_key = entry_key(game_for(mapdata), native_id) if native_id else ""
        kind = icon_key
        explicit_name = group.name
        poi = _make_poi(
            params,
            poi_id=group.id, kind=kind, source_kind="park", source_id=zone_id,
            anchor=group.anchor, explicit_name=explicit_name,
            icon_key=icon_key,
            derived_from=tuple([f"park:{item}" for item in zone_ids] + [
                f"building:{item}" for item in group.member_building_ids
            ]),
            semantic_level=SemanticLevel.FACILITY,
            group_id=group.id,
            parent_poi_id=group.parent_group_id,
            area_id=group.source_zone_id,
        )
        if poi is not None:
            result.append(poi)
    return result


def _collect_custom(
    mapdata: Any, params: POIJobParams,
) -> list[POI]:
    result: list[POI] = []
    if params.scope == "transit":
        return result
    for index, item in enumerate(params.custom_pois or ()):
        kind = _value_text(item.get("kind", "other")) or "other"
        custom_id = item.get("id", index)
        try:
            source_id = int(custom_id)
        except (TypeError, ValueError):
            source_id = index
        position = item.get("position") or {}
        x = item.get("x", position.get("x", 0.0) if isinstance(position, Mapping) else 0.0)
        z = item.get("z", position.get("z", 0.0) if isinstance(position, Mapping) else 0.0)
        y = item.get("y", position.get("y", 0.0) if isinstance(position, Mapping) else 0.0)
        icon_key = _value_text(item.get("icon_key", "")) or None
        poi = _make_poi(
            params,
            poi_id=f"c:{source_id}:{kind}", kind=kind,
            source_kind="custom", source_id=source_id,
            anchor=Vec3(float(x), float(y), float(z)),
            explicit_name=item.get("name", ""),
            priority=item.get("priority"), icon_key=icon_key,
            derived_from=(f"custom:{source_id}",),
        )
        if poi is not None:
            result.append(poi)
    return result


def _collect_lights(
    mapdata: Any, params: POIJobParams, *, session=None,
) -> list[POI]:
    """从共享世界坐标目录推导有效交通灯 POI。"""
    if params.scope == "transit":
        return []
    from ...traffic import ensure_snapshot
    traffic = session.traffic_snapshot() if session is not None else ensure_snapshot(mapdata.traffic)
    lights = getattr(traffic, "lights", ()) if traffic is not None else ()
    result: list[POI] = []
    for index, light in enumerate(lights or ()):
        if not bool(getattr(light, "active", True)):
            continue
        position = getattr(light, "position", None)
        if position is None:
            continue
        raw_id = getattr(light, "node_id", getattr(light, "id", index))
        try:
            source_id = int(raw_id)
        except (TypeError, ValueError):
            source_id = index
        poi = _make_poi(
            params,
            poi_id=f"traffic_light:{source_id}:traffic_light",
            kind="traffic_light", source_kind="traffic_light",
            icon_key=entry_key(game_for(mapdata), "traffic_light"),
            source_id=source_id, anchor=_center((), fallback=position),
            derived_from=(f"traffic_light:{source_id}",),
        )
        if poi is not None:
            result.append(poi)
    return result


def _collect_highway_gates(
    mapdata: Any, params: POIJobParams,
) -> list[POI]:
    """为位图和 SVG 消费者统一推导高速公路出入口 POI。"""
    if params.scope == "transit":
        return []
    from ...cmm.model import NetworkKind, RoadLevel
    highway_count: dict[int, int] = {}
    road_count: dict[int, int] = {}
    highways = []
    for segment in mapdata.networks:
        if segment.level is RoadLevel.HIGHWAY:
            highways.append(segment)
            counter = highway_count
        elif segment.kind is NetworkKind.ROAD:
            counter = road_count
        else:
            continue
        for node_id in (segment.start_id, segment.end_id):
            counter[node_id] = counter.get(node_id, 0) + 1

    gates: dict[int, str] = {}
    for segment in sorted(highways, key=lambda item: item.id):
        start_id, end_id = segment.start_id, segment.end_id
        lane_dir = segment.lane_summary.direction if segment.lane_summary else 0
        source_id, target_id = ((start_id, end_id) if lane_dir != -1 else (end_id, start_id))
        highway_at_source = highway_count.get(source_id, 0) - 1
        highway_at_target = highway_count.get(target_id, 0) - 1
        road_at_source = road_count.get(source_id, 0)
        road_at_target = road_count.get(target_id, 0)
        if highway_at_source >= 1 and highway_at_target == 0 and road_at_target >= 1:
            gates.setdefault(source_id, "highway_exit")
        elif highway_at_target >= 1 and highway_at_source == 0 and road_at_source >= 1:
            gates.setdefault(target_id, "highway_entrance")

    result: list[POI] = []
    for node_id, kind in sorted(gates.items()):
        node = mapdata.node(node_id)
        position = getattr(node, "pos", None) if node is not None else None
        if position is None:
            continue
        poi = _make_poi(
            params,
            poi_id=f"highway_gate:{node_id}:{kind}", kind=kind,
            icon_key=entry_key(game_for(mapdata), kind),
            source_kind="highway_gate", source_id=node_id,
            anchor=_center((), fallback=position),
            derived_from=(f"highway_gate:{node_id}",),
        )
        if poi is not None:
            result.append(poi)
    return result


def _representative_key(poi: POI) -> tuple[int, int, str]:
    return (-int(poi.priority), 0 if poi.name.source == "custom" else 1, str(poi.id))


def produce(
    mapdata: Any,
    job_params: POIJobParams | Mapping[str, Any] | None = None,
    *,
    style: Mapping[str, Any] | None = None,
    override_path: str | None = None,
    direct: dict | None = None,
    session=None,
) -> PoiCatalog:
    """生成 POI 目录，不修改源 MapDocument 或其实体。"""
    if job_params is None:
        params = POIJobParams.from_style(style) if style is not None else POIJobParams()
    elif isinstance(job_params, POIJobParams):
        params = job_params
    else:
        params = POIJobParams(**dict(job_params))

    if direct is None:
        direct = load_mapping(override_path)
    # 当前 POI 配置只控制设施子对象的展示，身份与分类始终完整推导。
    facility_catalog = (session.facility_catalog()
                        if session is not None else
                        build_facility_groups(mapdata))
    # 交通视图图标只来自线路站点；建筑仍供站名和设施服务使用。
    if params.scope == "transit":
        buildings, parks, facility_parents = [], [], []
    else:
        buildings = _collect_buildings(
            mapdata, params, facility_catalog)
        parks = _collect_parks(
            mapdata, params, facility_catalog)
        facility_parents = _collect_facility_parents(
            mapdata, facility_catalog, params)
    stops = _annotate_stop_groups(
        _collect_stops(mapdata, params, session=session),
        facility_catalog, params)
    lights = _collect_lights(mapdata, params, session=session)
    highway_gates = _collect_highway_gates(mapdata, params)
    custom = _collect_custom(mapdata, params)
    if not params.show_decorative_pois:
        # 合并只保留代表的身份和名称，必须先排除装饰候选，设施关系仍完整保留。
        buildings = [poi for poi in buildings if poi.kind not in DECORATIVE_POI_KINDS]
        parks = [poi for poi in parks if poi.kind not in DECORATIVE_POI_KINDS]
        facility_parents = [poi for poi in facility_parents
                            if poi.kind not in DECORATIVE_POI_KINDS]
    active_profile = params.active_profile
    if active_profile:
        profile = MergeProfile(
            view=params.scope,
            merge_enabled=bool(active_profile.get("merge_enabled", True)),
            groups=dict(active_profile.get("groups", {}) or {}),
            allow_different_station_names=bool(
                active_profile.get("allow_different_station_names", False)),
            building_merge_enabled=params.building_merge_enabled,
            transit_merge_enabled=params.transit_merge_enabled,
            block_gap_m=params.block_gap_m,
            hub_core_m=params.hub_core_m,
            block_geometry=(BlockGeometry(mapdata, buildings)
                            if (buildings and params.building_merge_enabled
                                and bool(active_profile.get("merge_enabled", True)))
                            else None),
        )
    else:
        profile = MergeProfile(
            view=params.scope,
            building_merge_enabled=params.building_merge_enabled,
            transit_merge_enabled=params.transit_merge_enabled,
            block_gap_m=params.block_gap_m,
            hub_core_m=params.hub_core_m,
            category_rules=dict(params.dedupe_overrides or {}),
            block_geometry=BlockGeometry(mapdata, buildings)
            if buildings and params.building_merge_enabled else None,
        )
    if buildings:
        buildings = resolve_identities(buildings, facility_catalog.building_parents)
    if params.transit_types is not None:
        enabled = {_kind_value(kind) for kind in params.transit_types}
        stops = [p for p in stops if p.kind in enabled]
    merged = merge([*facility_parents, *buildings, *stops, *parks], profile)

    def included(poi):
        if poi.source.kind == "custom" or poi.icon_key == GENERIC_BUILDING_ICON:
            return True
        entry = direct.get(poi.icon_key)
        if str(poi.semantic_level) == "AREA":
            return entry is None or entry["display"]
        return entry is not None and entry["display"]

    return PoiCatalog(
        pois=tuple(poi for poi in [*merged, *lights, *highway_gates, *custom]
                   if included(poi)),
        kinds=(*direct, GENERIC_BUILDING_KIND),
        scope=params.scope,
        params_fingerprint=params.fingerprint,
        issues=tuple(facility_catalog.issues) + tuple(
            f"功能区 {poi.source.id} 缺少图标映射（{poi.icon_key or '主建筑原生条目 ID 缺失'}），未生成图标。"
            for poi in parks if poi.icon_key not in direct
        ) + tuple(document_warnings(mapdata)),
        facility_groups=tuple(facility_catalog.groups),
    )
