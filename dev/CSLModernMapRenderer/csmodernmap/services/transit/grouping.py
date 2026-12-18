"""规范化并确定性分组 CMM 逻辑线路。"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable

from ...cmm import (
    MapDocument,
    JobParams,
    LineGroup,
    Route,
    Stop,
    TransitKind,
    TransitLine,
    stable_group_id,
)
from .native import line_stop_ids


@dataclass(frozen=True)
class NormalizedTransit:
    lines: tuple[TransitLine, ...]
    stops: tuple[Stop, ...]
    routes: tuple[Route, ...]


def normalize_transit(document: MapDocument) -> NormalizedTransit:
    """完整网络先分组再按作业筛选，避免选择改变线路组与换乘站身份。"""
    lines = tuple(line for line in document.transit_lines if line.kind is not TransitKind.OTHER)
    if document.metadata.origin.game.casefold() == "cs2":
        selected = {line.id for line in lines}
        routes = tuple(replace(route) for route in document.routes if route.line_id in selected)
        serving = {}
        for route in routes:
            for ident in route.stop_ids:
                serving.setdefault(ident, set()).add(route.line_id)
        stops = tuple(replace(stop, _identity_space="cs2-stop",
                              serving_line_ids=sorted(serving[stop.id]))
                      for stop in document.stops if stop.id in serving)
    else:
        by_key = {}
        routes = []
        for line in lines:
            route = document.primary_route(line.id)
            if route is None:
                continue
            nodes = []
            for ident in route.stop_ids:
                source = document.stop(ident)
                if source is None or source.network_node_id is None:
                    continue
                node = document.node(source.network_node_id)
                if node is None:
                    continue
                kind = source.kind if source.kind is not TransitKind.OTHER else line.kind
                key = (node.id, kind)
                if key not in by_key:
                    by_key[key] = replace(source, id=node.id, position=node.pos, kind=kind,
                                          serving_line_ids=[])
                stop = by_key[key]
                if line.id not in stop.serving_line_ids:
                    stop.serving_line_ids.append(line.id)
                nodes.append(node.id)
            if nodes:
                routes.append(replace(route, stop_ids=nodes, source_raw=route.source_raw or line.source_raw))
        stops = tuple(by_key.values())
        lines = tuple(sorted(lines, key=lambda line: line.id))
    return NormalizedTransit(lines, stops, tuple(routes))


def build_line_groups(mapdata: MapDocument, normalized: NormalizedTransit,
                      params: JobParams | None = None, *, stations=None) -> tuple[LineGroup, ...]:
    """不调用旧渲染代码，确定性地构建 CMM 线路分组。"""
    params = params or JobParams()
    station_of = {}
    if stations is None and params.grouping.sequence_fallback and any(stop.key.namespace for stop in normalized.stops):
        from ...services.station import group_stations
        from .native import station_constraints
        stations = group_stations(normalized.stops, None,
                                  station_constraints(normalized.stops, params.station_merge))
    if stations is not None and params.grouping.sequence_fallback:
        station_of = {ident: station.id for station in stations for ident in station.member_stop_ids}
    visits = {line.id: line_stop_ids(mapdata, line.id) for line in normalized.lines}
    lines = sorted(
        normalized.lines,
        key=lambda item: (-len(visits[item.id]), item.id),
    )

    def sequence(line: TransitLine) -> list[int]:
        values: list[int] = []
        for ident in visits[line.id]:
            value = station_of.get(ident, ident)
            if not values or values[-1] != value:
                values.append(value)
        return values

    def cyclic_key(values: list[int]) -> tuple[int, ...]:
        core = values[:-1] if len(values) >= 2 and values[0] == values[-1] else values
        if not core:
            return ()
        return min(tuple(base[index:] + base[:index])
                   for base in (core, list(reversed(core))) for index in range(len(base)))

    def reverse_equal(left: list[int], right: list[int]) -> bool:
        if len(left) != len(right) or not left:
            return False
        reversed_right = list(reversed(right))
        return any(left[index:] + left[:index] == reversed_right
                   for index in range(len(left)))

    def terminal_diff_ok(left: list[int], right: list[int],
                         left_set: frozenset[int], right_set: frozenset[int]) -> bool:
        left_only, right_only = left_set - right_set, right_set - left_set
        if len(left_only) > 1 or len(right_only) > 1:
            return False
        return (all(left.index(value) in (0, len(left) - 1) for value in left_only)
                and all(right.index(value) in (0, len(right) - 1) for value in right_only))

    def signature(line):
        values = sequence(line)
        loop = len(values) >= 2 and values[0] == values[-1]
        core = values[:-1] if loop else values
        return core, loop, frozenset(core), cyclic_key(core)

    def relation(left, right) -> str | None:
        left_core, left_loop, left_set, left_key = left
        right_core, right_loop, right_set, right_key = right
        if left_key == right_key:
            if left_loop and right_loop:
                return "overlay"
            if reverse_equal(left_core, right_core):
                return "opposite"
            if left_core == right_core:
                return "overlay"
        intersection = left_set & right_set
        minimum = min(len(left_set), len(right_set))
        threshold = params.grouping.share_ratio
        overlap = len(intersection) / minimum if minimum else 0.0
        partial = (params.grouping.merge_partial_overlap and minimum >= 3
                   and (overlap >= 0.70 or (threshold > 0 and overlap >= threshold)))
        if not partial and not (len(intersection) >= 3 and len(left_set ^ right_set) <= 2
                                and terminal_diff_ok(left_core, right_core, left_set, right_set)):
            return None
        left_projection = [value for value in left_core if value in intersection]
        right_projection = [value for value in right_core if value in intersection]
        if cyclic_key(left_projection) != cyclic_key(right_projection):
            return None
        if reverse_equal(left_projection, right_projection):
            return "opposite"
        return "overlay" if partial else None

    grouped: list[tuple[TransitLine, list[TransitLine], set[int]]] = []
    leftovers: list[TransitLine] = []
    if params.grouping.by_name:
        buckets: dict[tuple[TransitKind, str], list[TransitLine]] = {}
        for line in lines:
            name = line.name.strip()
            if name:
                buckets.setdefault((line.kind, name), []).append(line)
            else:
                leftovers.append(line)
        for members in buckets.values():
            if len(members) > 1:
                grouped.append((members[0], members[1:], set()))
            else:
                leftovers.extend(members)
    else:
        leftovers = list(lines)

    if params.grouping.sequence_fallback:
        pending_by_kind: dict[TransitKind, list[TransitLine]] = {}
        for line in leftovers:
            pending_by_kind.setdefault(line.kind, []).append(line)
        for kind_lines in pending_by_kind.values():
            local_groups: list[tuple[TransitLine, list[TransitLine], set[int]]] = []
            if len(kind_lines) == 1:
                grouped.append((kind_lines[0], [], set()))
                continue
            signatures = {}
            for line in kind_lines:
                current = signature(line)
                for primary, aliases, overlays in local_groups:
                    mode = relation(current, signatures[primary.id])
                    if mode is not None:
                        aliases.append(line)
                        if mode == "overlay":
                            overlays.add(line.id)
                        break
                else:
                    signatures[line.id] = current
                    local_groups.append((line, [], set()))
            grouped.extend(local_groups)
    else:
        grouped.extend((line, [], set()) for line in leftovers)

    return tuple(LineGroup(
        id=stable_group_id([primary.id, *(item.id for item in aliases)]),
        primary=primary,
        aliases=tuple(aliases),
        overlay_ids=frozenset(overlays),
    ) for primary, aliases, overlays in grouped)


def group_index(groups: Iterable[LineGroup]) -> dict[int, LineGroup]:
    return {line.id: group for group in groups for line in group.members}
