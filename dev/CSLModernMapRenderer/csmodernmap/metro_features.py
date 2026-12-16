"""根据参与示意图的站点选择画布尺寸。"""
from __future__ import annotations

import math

from .cmm import MapDocument
from .services.transit.native import line_stop_ids
from .transit import normalize_type


def metro_station_ids(mapdata: MapDocument, enabled_types) -> set:
    enabled = set(enabled_types or ())
    return {ident for line in mapdata.transit_lines if normalize_type(line.kind) in enabled
            for ident in line_stop_ids(mapdata, line.id)}


def recommended_metro_output_size(mapdata: MapDocument, enabled_types) -> int:
    """优先低分辨率配合紧凑字号；极端大线网才提升到 4K。"""
    count = len(metro_station_ids(mapdata, enabled_types))
    if count <= 180:
        return 1024
    if count <= 500:
        return 2048
    return 4096


def metro_content_canvas_size(mapdata: MapDocument, enabled_types,
                              long_edge: int,
                              rotation: int = 0) -> tuple[int, int]:
    """按旋转后的站点包围盒选择横/竖版，长边保持用户选择的分辨率。"""
    from .schematic_types import orient_world

    long_edge = max(int(long_edge), 128)
    station_ids = metro_station_ids(mapdata, enabled_types)
    cs2 = mapdata.metadata.origin.game.casefold() == "cs2"
    points = []
    for ident in station_ids:
        item = mapdata.stop(ident) if cs2 else mapdata.node(ident)
        if item is not None:
            pos = item.position if cs2 else item.pos
            points.append(orient_world(pos.x, pos.z, rotation))
    if len(points) < 2:
        return long_edge, long_edge
    span_x = max(x for x, _z in points) - min(x for x, _z in points)
    span_z = max(z for _x, z in points) - min(z for _x, z in points)
    dominant = max(span_x, span_z, 1.0)
    # 给近乎直线的线网保留站名宽度；平方根缓和真实地理比例，避免
    # 狭长城市生成难以阅读的横幅或竖条。
    raw_ratio = max(span_x, dominant * 0.12) / max(
        span_z, dominant * 0.12)
    ratio = max(1 / 1.65, min(math.sqrt(raw_ratio), 1.65))
    if 0.90 <= ratio <= 1.10:
        return long_edge, long_edge

    def rounded_side(value: float) -> int:
        quantum = 64 if long_edge >= 512 else 1
        side = int(round(value / quantum) * quantum)
        return max(128, min(side, long_edge))

    if ratio > 1.0:
        return long_edge, rounded_side(long_edge / ratio)
    return rounded_side(long_edge * ratio), long_edge
