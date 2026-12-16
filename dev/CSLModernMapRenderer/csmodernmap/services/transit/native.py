"""按游戏解析站点身份和线路访问顺序，迁移二代旧站点编辑。"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ...cmm import StopKey, StationMergeParams


def line_stop_ids(document, line_id: int) -> tuple[int, ...]:
    """按访问顺序保留重复站。一代站点以网络节点为键，二代站台以自身 ID 为键。"""
    if document.metadata.origin.game.casefold() == "cs2":
        return tuple(ident for route in sorted(document.routes_of_line(line_id), key=lambda r: r.id)
                     for ident in route.stop_ids if document.stop(ident) is not None)
    route = document.primary_route(line_id)
    if not route:
        return ()
    return tuple(stop.network_node_id for ident in route.stop_ids
                 if (stop := document.stop(ident)) is not None and stop.network_node_id is not None)


def station_constraints(stops, params: StationMergeParams):
    """将原生车站身份转换成现有分组约束，用户规则优先。"""
    from ..station.grouping import station_merge_policy

    stops = tuple(stops)
    grouped = {}
    for stop in stops:
        if stop.station_group is not None:
            grouped.setdefault((stop.station_group["entity_id"], stop.kind), []).append(stop.stop_key)
    blocked = {tuple(sorted(pair)) for pair in params.blocked_pairs}
    forced = list(params.forced_merges)
    parent = {stop.stop_key: stop.stop_key for stop in stops}

    def root(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def join(keys):
        keys = [key for key in keys if key in parent]
        if keys:
            target = root(keys[0])
            for key in keys[1:]:
                parent[root(key)] = target

    for keys in params.forced_merges:
        join(keys)
    # 阻止未知归属的近邻链间接合并不同车站；显式手工合并优先。
    identified = [stop for stop in stops if stop.station_group is not None]
    for index, left in enumerate(identified):
        for right in identified[index + 1:]:
            pair = tuple(sorted((left.stop_key, right.stop_key)))
            if (left.station_group["entity_id"] != right.station_group["entity_id"]
                    and left.kind == right.kind and root(left.stop_key) != root(right.stop_key)):
                blocked.add(pair)
    for (_, kind), keys in grouped.items():
        keys = tuple(sorted(keys))
        if len(keys) < 2 or not params.merge_enabled or not station_merge_policy(params, kind)[0]:
            continue
        roots = {root(key) for key in keys}
        # 自动规则不能通过重叠的手工组件绕过拆站约束。
        if any(root(a) in roots and root(b) in roots
               for a, b in blocked if a in parent and b in parent):
            continue
        forced.append(keys)
        join(keys)
    return replace(params, forced_merges=tuple(forced), blocked_pairs=tuple(sorted(blocked)))


def migrate_sidecar(sidecar, stops, source_map):
    from ...services.station.sidecar import StationSidecarError

    old_keys = {key for edit in sidecar.edits for key in edit.stop_keys if not key.startswith("cs2-stop:")}
    if not old_keys:
        return sidecar
    if not source_map or not sidecar.source_map or Path(sidecar.source_map).resolve() != Path(source_map).resolve():
        raise StationSidecarError("旧二代站点编辑与源文件不匹配，请重新指定；原文件已保留", ())
    candidates = {}
    for stop in stops:
        if stop.network_node_id is not None:
            candidates.setdefault(str(StopKey(stop.network_node_id, stop.kind)), []).append(stop.stop_key)
    if any(len(candidates.get(key, ())) != 1 for key in old_keys):
        raise StationSidecarError("旧二代站点编辑对应多个或缺失站台，请重新指定；原文件已保留", ())
    return replace(sidecar, edits=tuple(replace(edit, stop_keys=tuple(
        candidates[key][0] if key in old_keys else key for key in edit.stop_keys)) for edit in sidecar.edits))
