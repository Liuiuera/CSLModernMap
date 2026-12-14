"""构建跨输出共享的道路连通链和屏幕文字路径。

连通规则参考采用 MIT 许可证的 Vellum 实现；文字先由 Pillow 完整排版，再沿路径绘制，以保留字距和连字效果。"""
from dataclasses import dataclass
from math import atan2, degrees, hypot, isfinite
from typing import NamedTuple

from ..road_hierarchy import classify_segment


@dataclass(frozen=True)
class RoadChain:
    id: int
    text: str
    source: str
    level: str
    points: tuple
    members: tuple[int, ...]


def street_chains(mapdata, *, road_ids=None, stages=None):
    """将同名同类道路连接为可沿线排布文字的稳定链。"""
    segments = {}
    point_sets = {}
    groups = {}
    types = mapdata.segment_types
    for segment in mapdata.segments:
        if road_ids is not None and segment.id not in road_ids:
            continue
        custom = str(segment.custom_name or "").strip()
        text = custom or str(getattr(segment, "game_name", "") or "").strip()
        definition = types.get(segment.name) or types.get(segment.icls)
        if not text or definition is None:
            continue
        points = []
        for point in segment.points:
            if not points or (point.x, point.z) != (points[-1].x, points[-1].z):
                points.append(point)
        if len(points) < 2:
            continue
        level = classify_segment(segment, definition).value
        first = stages.get(segment.id, 100) if stages is not None else 100
        key = (text, "CUSTOM" if custom else "GAME", level, first)
        groups.setdefault(key, []).append(segment.id)
        segments[segment.id] = segment
        point_sets[segment.id] = points
    result = []
    for (text, source, level, _stage), ids in sorted(groups.items()):
        links = {}
        for id_ in ids:
            segment = segments[id_]
            for node in (segment.start_node_id, segment.end_node_id):
                links.setdefault(node, []).append(id_)
        unused = set(ids)
        while unused:
            seed = min(unused)
            unused.remove(seed)
            segment = segments[seed]
            points = list(point_sets[seed])
            members = [seed]
            ends = [segment.start_node_id, segment.end_node_id]
            for side in (0, 1):
                while True:
                    best = None
                    # 在路口继续连接名称和等级相同的最直未用路段，转角不超过 60 度。
                    for next_id in sorted(id_ for id_ in links[ends[side]] if id_ in unused):
                        other = segments[next_id]
                        extension = list(point_sets[next_id])
                        if side == 0:
                            if other.start_node_id == ends[0]:
                                extension.reverse()
                            a, b, c = extension[-2], points[0], points[1]
                            next_node = other.start_node_id if other.end_node_id == ends[0] else other.end_node_id
                            joint = extension[-1]
                        else:
                            if other.end_node_id == ends[1]:
                                extension.reverse()
                            a, b, c = points[-2], points[-1], extension[1]
                            next_node = other.end_node_id if other.start_node_id == ends[1] else other.start_node_id
                            joint = extension[0]
                        if hypot(joint.x-b.x, joint.z-b.z) > .01:
                            continue
                        incoming = atan2(b.z-a.z, b.x-a.x)
                        outgoing = atan2(c.z-b.z, c.x-b.x)
                        turn = abs((degrees(outgoing-incoming)+180) % 360-180)
                        if turn <= 60 and (best is None or turn < best[0]):
                            best = (turn, next_id, extension, next_node)
                    if best is None:
                        break
                    _, next_id, extension, next_node = best
                    unused.remove(next_id)
                    members.append(next_id)
                    points = extension[:-1] + points if side == 0 else points + extension[1:]
                    ends[side] = next_node
            result.append(RoadChain(min(members), text, source, level, tuple(points), tuple(sorted(members))))
    return result


# 近直线的最大偏移按字高计算，放置时使用字高下界，绘制时使用实测字高。
STRAIGHT_RATIO = 1 / 8


class StraightRun(NamedTuple):
    x: float
    y: float
    u_mid: float
    c: float
    s: float


def _straight_run(points, sample, center, reverse, width, stroke, extent):
    """只在能用首末采样准确复原碰撞框时，提前确定文字到弦的映射。"""
    if not (5 <= width <= 1e7 and width == int(width) and isfinite(stroke)):
        return None
    # 奇数宽度的末条带只有 1 px。与完整采样保持相同的浮点运算顺序。
    u0, u1 = 1, width - (0.5 if width % 2 else 1)
    direction = -1 if reverse else 1
    x0, y0, i = sample(center + direction*(u0-width/2), locate=True)
    x1, y1, j = sample(center + direction*(u1-width/2), locate=True)
    if i is None or j is None:
        return None
    dx, dy = x1-x0, y1-y0
    chord, arc = hypot(dx, dy), u1-u0
    # 可见字形至少占一像素，Pillow 描边上下各增加 round(stroke)。
    # 留出采样器允许越过折点的 1e-8 和浮点余量，不额外测量字体。
    guard = 1e-7
    limit = min(max(1, 2*round(stroke)) * STRAIGHT_RATIO, 1.0) - guard
    if not -1e-8 <= arc-chord <= min(limit, .02*arc):
        return None
    c, s = dx/chord, dy/chord
    angle = degrees(atan2(dy, dx))
    left, right = sorted((x0, x1))
    top, bottom = sorted((y0, y1))
    if max(abs(left), abs(right), abs(top), abs(bottom), center) > 1e7:
        return None
    first, last = sorted((i, j))
    for k in range(first, last+1):
        a, b = points[k], points[k+1]
        if a == b:
            continue
        tx, ty = (b[0]-a[0])*direction, (b[1]-a[1])*direction
        # 各轴分别单调，所有读向角都在同一 30 度区间，故不会触发角度淘汰。
        if (tx*dx < 0 or ty*dy < 0
                or not abs(degrees(atan2(ty, tx))-angle) < 15-guard):
            return None
        if k < last:
            # 段内垂距的最大值在端点。折点过近时，旧采样器的容差可能改变极值。
            x, y = b
            if ((not left+guard < x < right-guard and not left == x == right)
                    or (not top+guard < y < bottom-guard and not top == y == bottom)
                    or not abs((y-y0)*c - (x-x0)*s) < limit):
                return None
    return (StraightRun(x0+dx/2, y0+dy/2, u0+arc/2, c, s),
            (left-extent, top-extent, right+extent, bottom+extent))


def text_path(points, width, spacing, stroke, height, *, padding=4, straight=False):
    """为整段文字生成条带位置。启用 straight 后，近直线可用 StraightRun 代替条带。"""
    points = [tuple(point) for point in points]
    lengths = [hypot(b[0]-a[0], b[1]-a[1]) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    margin = width / 2 + stroke + padding
    if total < 2 * margin:
        return []

    def sample(distance, locate=False):
        acc = 0
        for index, length in enumerate(lengths):
            if length > 0 and distance <= acc + length + 1e-8:
                a, b = points[index], points[index+1]
                t = (distance-acc) / length
                return (a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t,
                        index if locate else degrees(atan2(b[1]-a[1], b[0]-a[0])))
            acc += length
        return *points[-1], None if locate else 0

    centers = [total / 2] if total < spacing * 1.5 else []
    center = max(spacing / 2, margin)
    while not centers and center <= total-margin:
        centers.append(center)
        center += spacing
    if centers and len(centers) == 1 and total >= spacing * 1.5:
        while center <= total-margin:
            centers.append(center)
            center += spacing
    result = []
    for center in centers:
        middle = sample(center)
        reverse = not -90-1e-7 <= middle[2] <= 90+1e-7
        extent = height / 2 + stroke + padding
        if straight:
            run = _straight_run(points, sample, center, reverse, width, stroke, extent)
            if run is not None:
                result.append((middle, *run))
                continue
        strips = []
        for u in range(0, int(width), 2):
            span = min(2, width-u)
            offset = u+span/2-width/2
            x, y, angle = sample(center-offset if reverse else center+offset)
            if reverse:
                angle = (angle+360) % 360-180
            strips.append((x, y, angle, u, span))
        angles = [strip[2] for strip in strips]
        if max(angles)-min(angles) > 60 or any(abs(b-a) > 30 for a, b in zip(angles, angles[1:])):
            continue
        box = (min(strip[0] for strip in strips)-extent, min(strip[1] for strip in strips)-extent,
               max(strip[0] for strip in strips)+extent, max(strip[1] for strip in strips)+extent)
        result.append((middle, strips, box))
    return result
