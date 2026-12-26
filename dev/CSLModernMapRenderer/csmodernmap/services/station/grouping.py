"""按既有距离规则对站点进行确定性分组。"""
from __future__ import annotations

import hashlib
import math
from typing import Iterable, Mapping

from ...cmm import (
    LineGroup,
    Station,
    StationMergeParams,
    Stop,
    TransitKind,
    Vec3,
    normalize_transit_kind,
)


def station_merge_policy(params: StationMergeParams, kind) -> tuple[bool, float]:
    name = normalize_transit_kind(kind).value
    category = name.casefold()
    if category in {"trolleybus", "tram"}:
        category = "bus"
    elif category == "ferry":
        category = "ship"
    value = params.overrides.get(category, params.overrides.get(name))
    if isinstance(value, Mapping):
        return bool(value.get("enabled", params.merge_enabled)), max(float(value.get("distance", params.merge_range)), 1e-6)
    if value is not None:
        return params.merge_enabled, max(float(value), 1e-6)
    return params.merge_enabled, max(float(params.merge_range), 1e-6)


def _can_merge(a: Stop, b: Stop, params: StationMergeParams) -> bool:
    ak = a.kind
    bk = b.kind
    if ak is TransitKind.OTHER or bk is TransitKind.OTHER:
        return False
    if ak is bk:
        return True
    if params.merge_bus_tram and ak in {TransitKind.BUS, TransitKind.TROLLEYBUS, TransitKind.TRAM} \
            and bk in {TransitKind.BUS, TransitKind.TROLLEYBUS, TransitKind.TRAM}:
        return True
    if params.merge_train_metro and ak in {TransitKind.TRAIN, TransitKind.METRO} \
            and bk in {TransitKind.TRAIN, TransitKind.METRO}:
        return True
    return False


def _station_id(keys: Iterable[str]) -> str:
    token = "|".join(sorted(set(keys)))
    return "ST-" + hashlib.sha1(token.encode("utf-8")).hexdigest()[:12]


def _station_from_indices(values: list[Stop], indices: Iterable[int],
                          group_of: Mapping[int, LineGroup] | None,
                          merge_params: dict) -> Station:
    """构建单个站点，同时保持成员和服务线路顺序稳定。"""
    member_stops = [values[index] for index in indices]
    keys = sorted(item.stop_key for item in member_stops)
    position = Vec3(
        sum(item.position.x for item in member_stops) / len(member_stops),
        sum(item.position.y for item in member_stops) / len(member_stops),
        sum(item.position.z for item in member_stops) / len(member_stops),
    )
    line_ids: list[int] = []
    for stop in member_stops:
        for line_id in stop.serving_line_ids:
            if line_id not in line_ids:
                line_ids.append(line_id)
    group_ids: list[int] = []
    for line_id in line_ids:
        group = (group_of or {}).get(line_id)
        if group is not None and group.id not in group_ids:
            group_ids.append(group.id)
    if not group_of:
        for stop in member_stops:
            for group_id in stop.serving_group_ids:
                if group_id not in group_ids:
                    group_ids.append(group_id)
    return Station(
        id=_station_id(keys),
        member_stop_ids=[item.id for item in member_stops],
        member_stop_keys=keys,
        position=position,
        name=next((item.name for item in member_stops if item.name.text), member_stops[0].name),
        serving_line_ids=line_ids,
        serving_group_ids=group_ids,
        derived_from=keys,
        merge_params=merge_params.copy(),
    )


def station_root(parent: dict[str, str], key: str) -> str:
    while parent[key] != key:
        parent[key] = parent[parent[key]]
        key = parent[key]
    return key


def join_stops(parent: dict[str, str], keys: Iterable[str]) -> None:
    known = (key for key in keys if key in parent)
    first = next(known, None)
    if first is not None:
        target = station_root(parent, first)
        for key in known:
            parent[station_root(parent, key)] = target


def group_stations(stops: Iterable[Stop], group_of: Mapping[int, LineGroup] | None = None,
                   params: StationMergeParams | None = None) -> tuple[Station, ...]:
    """按稳定的站点顺序扩展邻域，强制合并的成员始终一起加入。"""
    params = params or StationMergeParams()
    values = sorted(stops, key=lambda item: item.stop_key)
    if not values:
        return ()
    forced: dict[int, list[int]] = {}
    blocked = set(params.blocked_pairs)
    if params.forced_merges or blocked:
        keys = [stop.stop_key for stop in values]
    if params.forced_merges:
        parent = {key: key for key in keys}
        for group in params.forced_merges:
            join_stops(parent, group)
        components: dict[str, list[int]] = {}
        for index, key in enumerate(keys):
            components.setdefault(station_root(parent, key), []).append(index)
        forced = {i: group for group in components.values() if len(group) > 1 for i in group}

    merge_params = {
        "merge_enabled": params.merge_enabled,
        "merge_range": params.merge_range,
        "merge_bus_tram": params.merge_bus_tram,
        "merge_train_metro": params.merge_train_metro,
    }
    if params.forced_merges or blocked:
        merge_params["blocked_pairs"] = tuple(sorted(params.blocked_pairs))
        merge_params["forced_merges"] = tuple(sorted(params.forced_merges))

    policies = {kind: station_merge_policy(params, kind) for kind in {stop.kind for stop in values}}
    max_range = max(params.merge_range, 1e-6, *(distance for _, distance in policies.values()))
    grid: dict[tuple[int, int], list[int]] = {}
    for index, stop in enumerate(values):
        grid.setdefault((math.floor(stop.position.x / max_range),
                         math.floor(stop.position.z / max_range)), []).append(index)

    used = [False] * len(values)
    result: list[Station] = []
    for seed_index in range(len(values)):
        if used[seed_index]:
            continue
        members = list(forced.get(seed_index, (seed_index,)))
        for index in members:
            used[index] = True
        stack = members.copy()
        while stack and params.merge_enabled:
            current_index = stack.pop()
            current = values[current_index]
            allow_current, range_current = policies[current.kind]
            if not allow_current:
                continue
            cell_x = math.floor(current.position.x / max_range)
            cell_z = math.floor(current.position.z / max_range)
            for gx in (cell_x - 1, cell_x, cell_x + 1):
                for gz in (cell_z - 1, cell_z, cell_z + 1):
                    for other_index in grid.get((gx, gz), ()):
                        if used[other_index]:
                            continue
                        other = values[other_index]
                        allow_other, range_other = policies[other.kind]
                        if not allow_other or not _can_merge(current, other, params):
                            continue
                        distance_sq = ((other.position.x - current.position.x) ** 2
                                       + (other.position.z - current.position.z) ** 2)
                        if distance_sq > min(range_current, range_other) ** 2:
                            continue
                        candidate = forced.get(other_index, (other_index,))
                        if blocked and any(tuple(sorted((keys[a], keys[b]))) in blocked
                                           for a in members for b in candidate):
                            continue
                        for index in candidate:
                            used[index] = True
                        members.extend(candidate)
                        stack.extend(candidate)
        result.append(_station_from_indices(values, members, group_of, merge_params))
    return tuple(sorted(result, key=lambda item: str(item.id)))


def is_transfer_station(station: Station) -> bool:
    """换乘语义依据两个逻辑分组，而非两条源线路。"""
    return len(set(station.serving_group_ids)) >= 2
