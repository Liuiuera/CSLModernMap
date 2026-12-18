"""将道路局部高度约束编译为预览绘制层级。

预览和 PNG 共用本模块。绘制等级作用于完整路面而非单次描边；通过交叉点之间的分段消除整条道路的循环约束。人为切分边不会成为道路边界。"""
from __future__ import annotations

from .performance import perf_span, current_recorder

from collections import defaultdict, deque
from dataclasses import dataclass, field
from itertools import pairwise
from math import hypot, floor

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPainterPath, QPainterPathStroker

from .road_geometry import (ROAD_ORDER_VERSION as VERSION, HEIGHT_EPSILON, clip_polyline_span, _point_at_distance,
                            scale_footprint_width,
                            build_junction_mesh, junction_primary)
from .road_hierarchy import RoadLevel, road_level_rank

_EPS = 1e-6


class LocalRoadCutError(ValueError):
    """局部切口无法表达；调用方保留尚未切开的完整路面。"""
    def __init__(self, road_id, distance, reason):
        self.road_id, self.distance, self.reason = road_id, distance, reason
        super().__init__(f"Road {road_id} cut at {distance:g}: {reason}")


def road_warning(report):
    from . import i18n
    return i18n.tr("gui.roads.local_flat_fallback") if report.get("flatGroups") else None


def _path(points, closed=True):
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    if points:
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        if closed:
            path.closeSubpath()
    return path


def _rings(path):
    result = []
    # 查找物理边界前先移除环绕规则产生的重叠和回绕边，避免描边连接内的三角形内环。
    for polygon in path.simplified().toFillPolygons():
        ring = tuple((p.x(), p.y()) for p in polygon)
        area = sum(a[0]*b[1]-b[0]*a[1] for a, b in zip(ring, ring[1:]))
        if len(ring) >= 4 and abs(area) > _EPS:
            result.append(ring)
    return result


class _ProjectionIndex:
    """在短连续中心线段上执行精确最近路段查询；单次编译时构建，并在等距时保持源路段顺序。"""
    def __init__(self, points):
        segments = []
        distance = 0.0
        for index, (a, b) in enumerate(zip(points, points[1:])):
            dx, dz = b.x-a.x, b.z-a.z
            length = hypot(dx, dz)
            if length <= _EPS:
                continue
            segments.append((index, a, dx, dz, b.y-a.y, length,
                             length*length, distance, b))
            distance += length
        self.blocks = []
        for offset in range(0, len(segments), 8):
            chunk = segments[offset:offset+8]
            self.blocks.append((min(min(s[1].x, s[8].x) for s in chunk),
                                min(min(s[1].z, s[8].z) for s in chunk),
                                max(max(s[1].x, s[8].x) for s in chunk),
                                max(max(s[1].z, s[8].z) for s in chunk), chunk))

    def project(self, x, z):
        candidates = []
        for x0, z0, x1, z1, segments in self.blocks:
            dx, dz = max(x0-x, 0.0, x-x1), max(z0-z, 0.0, z-z1)
            candidates.append((dx*dx+dz*dz, segments))
        candidates.sort(key=lambda item: item[0])
        best_error, best_index = float('inf'), float('inf')
        best_y = best_distance = 0.0
        for lower, segments in candidates:
            # 保守余量只影响剪枝，不改变查询结果。
            if lower > best_error + 1e-12 * max(1.0, best_error):
                break
            for index, a, dx, dz, dy, length, squared, distance, _ in segments:
                t = max(0.0, min(1.0, ((x-a.x)*dx+(z-a.z)*dz)/squared))
                error = (x-a.x-t*dx)**2 + (z-a.z-t*dz)**2
                if error < best_error or (error == best_error and index < best_index):
                    best_error, best_index = error, index
                    best_y, best_distance = a.y+dy*t, distance+t*length
        return best_y, best_distance


def _projection(road, x, z, indexes):
    """返回局部中心线高度和弧长；零也是有效高度。"""
    if road.id not in indexes:
        indexes[road.id] = _ProjectionIndex(road.points)
    return indexes[road.id].project(x, z)


def _cut(road, distance):
    points = clip_polyline_span(road.points, distance, .02)
    a, b = points[0], points[-1]
    return ((a.x+b.x)*.5, (a.z+b.z)*.5), (b.x-a.x, b.z-a.z)


def _split_surface(path, road, start, end, indexes, *, rings=None):
    """沿最近的横向边界弦切分，而非无限直线，以免切到发夹弯的另一支。"""
    point, normal = _cut(road, end)
    if rings is None:
        rings = _rings(path)
    hits = []
    for ring_index, ring in enumerate(rings):
        for index, (a, b) in enumerate(zip(ring, ring[1:])):
            da = (a[0]-point[0])*normal[0] + (a[1]-point[1])*normal[1]
            db = (b[0]-point[0])*normal[0] + (b[1]-point[1])*normal[1]
            if abs(da-db) < 1e-12 or (da < 0) == (db < 0):
                continue
            t = da/(da-db)
            p = a[0]+t*(b[0]-a[0]), a[1]+t*(b[1]-a[1])
            side = -(p[0]-point[0])*normal[1] + (p[1]-point[1])*normal[0]
            hits.append((side, ring_index, index+t, p))
    negative = [hit for hit in hits if hit[0] < 0]
    positive = [hit for hit in hits if hit[0] >= 0]
    if not negative or not positive:
        raise LocalRoadCutError(road.id, end, 'cut_not_found')
    left, right = max(negative), min(positive)
    if left[1] != right[1]:
        raise LocalRoadCutError(road.id, end, 'separate_rings')
    ring = rings[left[1]][:-1]
    count = len(ring)

    def arc(a, b):
        stop = b[2] if b[2] > a[2] else b[2]+count
        return [a[3], *[ring[i % count] for i in range(floor(a[2])+1, floor(stop)+1)], b[3]]

    first, second = _path(arc(left, right)), _path(arc(right, left))
    x, z, _, _ = _point_at_distance(road.points, (start+end)*.5)
    if second.contains(QPointF(x, z)):
        first, second = second, first
    for index, other in enumerate(rings):
        if index == left[1]:
            continue
        # 不连通的占地区块仍保持各自的局部弧长归属。
        distance = _projection(road, *other[0], indexes)[1]
        if distance < end:
            first = first.united(_path(other))
        else:
            second = second.united(_path(other))
    return first, second


_FULL_EDGE = ((0.0, 1.0),)
_OUTSIDE = (None,)


def _clip_parameters(a, b, region, index):
    """保留间断标记。相邻的源边在精确阶段可能已被拆到不同的轮廓中。"""
    dx, dz = b[0]-a[0], b[1]-a[1]
    values = _edge_cuts(a, dx, dz, index.candidates(a, b))
    intervals = []
    for t0, t1 in zip(values, values[1:]):
        t = (t0+t1)*.5
        x, z = a[0]+t*dx, a[1]+t*dz
        # Qt contains 是半开判断，保留边界重合时原有的四向微探测。
        inside = (region.contains(QPointF(x, z))
                  or region.contains(QPointF(x+_EPS, z)) or region.contains(QPointF(x-_EPS, z))
                  or region.contains(QPointF(x, z+_EPS)) or region.contains(QPointF(x, z-_EPS)))
        if len(values) == 2:
            return _FULL_EDGE if inside else _OUTSIDE
        intervals.append((t0, t1) if inside else None)
    return tuple(intervals)


def _clip_lines(lines, region, rings, *, edge_cache=None):
    """只裁剪源边，不为人为切分边描边。缓存只属于本次未切分的分色区域。"""
    index = None
    result = []
    for line in lines:
        run = []
        for a, b in zip(line, line[1:]):
            intervals = edge_cache.get((a, b)) if edge_cache is not None else None
            if intervals is None:
                if index is None:
                    index = _BoundaryIndex(rings)
                intervals = _clip_parameters(a, b, region, index)
                if edge_cache is not None:
                    edge_cache[a, b] = intervals
            for span in intervals:
                if span is None:
                    if run:
                        result.append(tuple(run))
                        run = []
                    continue
                t0, t1 = span
                dx, dz = b[0]-a[0], b[1]-a[1]
                start = (a[0]+t0*dx, a[1]+t0*dz)
                if run and hypot(run[-1][0]-start[0], run[-1][1]-start[1]) > _EPS:
                    result.append(tuple(run))
                    run = []
                if not run:
                    run.append(start)
                run.append((a[0]+t1*dx, a[1]+t1*dz))
        if run:
            result.append(tuple(run))
    return tuple(result)


@dataclass
class RoadPaint:
    road: object
    rings: tuple
    boundaries: tuple
    polygons: tuple = ()


def display_paint_regions(piece, quay_scale, centerlines, *, footprint_factors=None):
    """两套绘图器共用横向缩放的填充和源边；原排序几何保持不变。"""
    regions = piece.paint_regions
    # 接缝重着色不改变足迹归属；同一道路的各色区域必须使用同一投影轴。
    road = piece.road
    factor = (footprint_factors[road.level.value, road.mode] if footprint_factors is not None
              else quay_scale if road.level is RoadLevel.QUAY else 1.0)
    if factor == 1.0 or not regions:
        return regions

    def shrink(points):
        try:
            return scale_footprint_width(points, centerlines[road.id], factor)
        except ValueError as error:
            raise ValueError(f'Road {road.id}: {error}') from error

    result = []
    for region in regions:
        result.append(RoadPaint(region.road,
                          tuple(shrink(ring) for ring in region.rings),
                          tuple(shrink(line) for line in region.boundaries),
                          tuple(tuple(shrink(ring) for ring in polygon)
                                for polygon in region.polygons)))
    return tuple(result)


def display_road_regions(scene, order, factors):
    """预览和 PNG 共用显示几何，只有 PNG 分块需要裁剪范围。"""
    from .road_geometry import footprint_centerlines
    axes = footprint_centerlines(scene) if any(v != 1.0 for v in factors.values()) else {}
    return {(road.id, piece.index): display_paint_regions(piece, 1, axes, footprint_factors=factors)
            for road in scene.roads for piece in order.pieces[road.id]}


def pixel_road_geometry(scene, order, factors):
    """显示范围来自缩放后的几何；不可用原足迹范围裁掉放宽的道路。"""
    regions = display_road_regions(scene, order, factors)
    bounds = {}
    for road in scene.roads:
        points = []
        for piece in order.pieces[road.id]:
            paints = regions[road.id, piece.index]
            points.extend(point for paint in paints for ring in paint.rings for point in ring)
        bounds[road.id] = ((min(p[0] for p in points), min(p[1] for p in points),
                            max(p[0] for p in points), max(p[1] for p in points))
                           if points else road.bbox)
    return regions, bounds


@dataclass
class RoadPiece:
    road: object
    index: int
    start: float
    end: float
    rank: int = 0
    rings: tuple = ()
    boundaries: tuple = ()
    paints: tuple = ()
    flat_group: int | None = None
    polygons: tuple = ()

    @property
    def paint_regions(self):
        return self.paints or (RoadPaint(self.road, self.rings, self.boundaries, self.polygons),)

    @property
    def points(self):
        return clip_polyline_span(self.road.points, (self.start+self.end)*.5,
                                  self.end-self.start)


@dataclass
class RoadOrder:
    pieces: dict[int, list[RoadPiece]] = field(default_factory=dict)
    diagnostics: dict = field(default_factory=dict)


def _polygons(path):
    """为 GeoJSON 显式保留孔洞；PNG 使用 Qt 重排方向的填充环。"""
    rings = [tuple((p.x(), p.y()) for p in polygon)
             for polygon in path.simplified().toSubpathPolygons()]
    rings = [ring for ring in rings if len(ring) >= 4]
    rings.sort(key=lambda ring: abs(sum(a[0]*b[1]-b[0]*a[1]
                                     for a, b in zip(ring, ring[1:]))), reverse=True)
    polygons = []
    for ring in rings:
        point = QPointF(*ring[0])
        containing = [index for index, polygon in enumerate(polygons)
                      if _path(polygon[0]).contains(point)]
        if containing and not any(_path(hole).contains(point)
                                  for index in containing for hole in polygons[index][1:]):
            polygons[containing[-1]].append(ring)
        else:
            polygons.append([ring])
    return tuple(tuple(polygon) for polygon in polygons)


def _junction_paint_masks(scene, paths, height_ranges):
    masks = defaultdict(list)
    seams = defaultdict(list)
    for junction in sorted(scene.junctions, key=lambda item: item.node_id):
        modes = defaultdict(list)
        for sid in junction.segment_ids:
            road = scene.roads_by_id[sid]
            if road.footprint is not None:
                endpoint = road.points[0] if road.start_node_id == junction.node_id else road.points[-1]
                modes[road.mode].append((endpoint.y, road))
        for candidates in modes.values():
            groups = []
            for height, road in sorted(candidates, key=lambda item: (item[0], item[1].id)):
                if not groups or (scene.height_reliable and height-groups[-1][0][0] > HEIGHT_EPSILON):
                    groups.append([])
                groups[-1].append((height, road))
            for group in groups:
                if len(group) < 2:
                    continue
                roads = [road for _, road in group]
                same_style = all(road.level is roads[0].level for road in roads)
                same_grade = (max(height_ranges[road.id][1] for road in roads)
                              - min(height_ranges[road.id][0] for road in roads) < HEIGHT_EPSILON)
                if same_style and same_grade:
                    continue
                active = type(junction)(junction.node_id, tuple(road.id for road in roads),
                                        junction.x, junction.z, junction.mean_y, junction.bbox)
                primary = junction_primary(scene, active)
                mesh = build_junction_mesh(scene, active, lambda road: road.width, lambda road: 0)
                mask, surface = QPainterPath(), QPainterPath()
                for ring in mesh.inner:
                    mask = mask.united(_path(ring))
                for road in roads:
                    surface = surface.united(paths[road.id])
                mask = mask.intersected(surface)
                for index, road in enumerate(roads):
                    for other in roads[index+1:]:
                        seams[min(road.id, other.id), max(road.id, other.id)].append(mask)
                for road in roads:
                    if road.level is not primary.level:
                        masks[road.id].append((primary, mask))
    for entries in masks.values():
        entries.sort(key=lambda item: (road_level_rank(item[0].level),
                                      item[0].width, item[0].id), reverse=True)
    return masks, seams


@dataclass
class _PaintArea:
    """Qt 区域只在同一份 RoadGeometry 内交接，公开的 RoadPaint 不持有它。"""
    owner: object
    path: QPainterPath
    rings: tuple
    polygons: tuple
    edges: dict | None

    def clip(self, boundaries):
        lines = _clip_lines(boundaries, self.path, self.rings, edge_cache=self.edges)
        return RoadPaint(self.owner, self.rings, lines, self.polygons)


def _paint_areas(road, region, masks, retain):
    def area(owner, path):
        return _PaintArea(owner, path, tuple(_rings(path)), _polygons(path), {} if retain else None)

    remaining = region
    result = []
    for primary, mask in masks:
        painted = remaining.intersected(mask)
        if painted.isEmpty():
            continue
        # 只转移样式，各片段保持局部深度等级，包括坡道和桥梁落地点。
        result.append(area(primary, painted))
        remaining = remaining.subtracted(painted)
    if result and not remaining.isEmpty():
        result.insert(0, area(road, remaining))
    return result


def _ranks(nodes, constraints):
    outgoing = defaultdict(set)
    degree = {node: 0 for node in nodes}
    ranks = dict.fromkeys(nodes, 0)
    for a, b in constraints:
        if a != b and b not in outgoing[a]:
            outgoing[a].add(b); degree[b] += 1
    ready = deque(sorted(node for node, value in degree.items() if value == 0))
    while ready:
        a = ready.popleft()
        for b in sorted(outgoing[a]):
            ranks[b] = max(ranks[b], ranks[a]+1)
            degree[b] -= 1
            if degree[b] == 0:
                ready.append(b)
    return ranks, {node for node, value in degree.items() if value}


def _local_ranks(nodes, constraints):
    """仅将强连通冲突组收缩为同层；循环下游和组间约束仍参与排序。"""
    ranks, blocked = _ranks(nodes, constraints)
    if not blocked:
        return ranks, {}
    outgoing, incoming = defaultdict(set), defaultdict(set)
    for a, b in constraints:
        if a in blocked and b in blocked:
            outgoing[a].add(b)
            incoming[b].add(a)
    # 迭代 Kosaraju，避免长约束链耗尽 Python 递归栈。
    visited, finished = set(), []
    for node in sorted(blocked):
        if node in visited:
            continue
        visited.add(node)
        stack = [(node, iter(sorted(outgoing[node])))]
        while stack:
            current, neighbors = stack[-1]
            neighbor = next(neighbors, None)
            if neighbor is None:
                finished.append(current)
                stack.pop()
            elif neighbor not in visited:
                visited.add(neighbor)
                stack.append((neighbor, iter(sorted(outgoing[neighbor]))))
    assigned, groups = set(), []
    for node in reversed(finished):
        if node in assigned:
            continue
        group, stack = [], [node]
        assigned.add(node)
        while stack:
            current = stack.pop()
            group.append(current)
            for neighbor in sorted(incoming[current]):
                if neighbor not in assigned:
                    assigned.add(neighbor)
                    stack.append(neighbor)
        if len(group) > 1:
            groups.append(sorted(group))
    groups.sort()
    owners = {node: node for node in nodes}
    flat = {}
    for group_id, group in enumerate(groups, 1):
        for node in group:
            owners[node], flat[node] = group[0], group_id
    edges = {(owners[a], owners[b]) for a, b in constraints if owners[a] != owners[b]}
    group_ranks, remaining = _ranks(set(owners.values()), edges)
    if remaining:
        raise RuntimeError("Road constraint condensation is cyclic")
    return {node: group_ranks[owners[node]] for node in nodes}, flat


def flat_piece_key(piece):
    return road_level_rank(piece.road.level), piece.road.id, piece.index


def _edge_cuts(a, dx, dz, boundaries):
    """裁剪和消缝共用交点及端点容差。"""
    values = {0.0, 1.0}
    for c, d in boundaries:
        ex, ez = d[0]-c[0], d[1]-c[1]
        determinant = dx*ez-dz*ex
        if abs(determinant) <= _EPS:
            continue
        cx, cz = c[0]-a[0], c[1]-a[1]
        t, u = (cx*ez-cz*ex)/determinant, (cx*dz-cz*dx)/determinant
        if 0 < t < 1 and -_EPS <= u <= 1+_EPS:
            values.add(t)
    return sorted(values)


def _edge_spans(a, b, boundaries):
    dx, dz = b[0]-a[0], b[1]-a[1]
    values = _edge_cuts(a, dx, dz, boundaries)
    return [((a[0]+t0*dx, a[1]+t0*dz), (a[0]+t1*dx, a[1]+t1*dz))
            for t0, t1 in zip(values, values[1:]) if t1-t0 > _EPS]


class _BoundaryIndex:
    """逐环保存相邻边的包围框。长斜边不展开网格，环间不连线。"""

    def __init__(self, rings):
        self.blocks = []
        for ring in rings:
            for i in range(0, len(ring)-1, 16):
                # 连续两块共用一个顶点，每条边恰好出现一次。
                points = ring[i:i+17]
                xs, zs = zip(*points)
                left, right = min(xs), max(xs)
                top, bottom = min(zs), max(zs)
                # _edge_cuts 允许线段参数略微越过端点。块跨度是每条边跨度的上界。
                px = (right-left)*_EPS + 1e-9
                pz = (bottom-top)*_EPS + 1e-9
                self.blocks.append((left-px, right+px, top-pz, bottom+pz, px, pz, points))

    def candidates(self, a, b, bounds=None):
        if bounds is None:
            bounds = (min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1]))
        x0, x1, z0, z1 = bounds
        for left, right, top, bottom, px, pz, points in self.blocks:
            if left > x1 or right < x0 or top > z1 or bottom < z0:
                continue
            xmin, xmax, zmin, zmax = x0-px, x1+px, z0-pz, z1+pz
            for c, d in pairwise(points):
                if (c[0] < xmin and d[0] < xmin or c[0] > xmax and d[0] > xmax or
                        c[1] < zmin and d[1] < zmin or c[1] > zmax and d[1] > zmax):
                    continue
                yield c, d


@dataclass
class RoadGeometry:
    """同一场景两种精度共用原始环和未切分的分色区域。片段单独提取。"""
    scene: object
    paths: dict
    height_ranges: dict
    incidence: dict
    paint_masks: dict
    seams: dict
    rings: dict = field(default_factory=dict)
    paint_areas: dict = field(default_factory=dict)
    perimeters: dict = field(default_factory=dict)

    def perimeter(self, road, retain):
        original = self.perimeters.pop(road.id, None)
        if original is None:
            original = tuple((p.x, p.z) for p in road.footprint.points)
            if original and original[0] != original[-1]:
                original += (original[0],)
        if retain:
            self.perimeters[road.id] = original
        return original

    def paint(self, road, region, boundaries, retain):
        areas = self.paint_areas.pop(road.id, None)
        whole = region is self.paths[road.id]
        # 片段的分色与剩余区域都要根据实际切口重算，即便只有一次成功切分。
        if not whole or areas is None:
            areas = _paint_areas(road, region, self.paint_masks[road.id], whole and retain)
        if whole and retain:
            self.paint_areas[road.id] = areas
        return tuple(area.clip(boundaries) for area in areas)

    def surface_rings(self, road_id):
        if road_id not in self.rings:
            self.rings[road_id] = tuple(_rings(self.paths[road_id]))
        return self.rings[road_id]


def _outer_boundaries(road, original, geometry, neighbor_cache, projection_indexes):
    """按拓扑和实际覆盖消除横向内部接缝，包括桥梁落地点。"""
    scene, paths, incidence = geometry.scene, geometry.paths, geometry.incidence
    low_a, high_a = geometry.height_ranges[road.id]
    lines, run = [], []
    neighbors = []
    neighbor_ids = set(incidence[road.start_node_id]) | set(incidence[road.end_node_id])
    for other_id in sorted(neighbor_ids - {road.id}):
        other = scene.roads_by_id[other_id]
        if other.footprint is None:
            continue
        if other_id not in neighbor_cache:
            stroke = QPainterPathStroker()
            stroke.setWidth(.1)
            # 仅需判断点是否在路面或描边内，不构造整块多边形并集。
            surface = paths[other_id]
            border = stroke.createStroke(surface)
            bbox = surface.boundingRect().united(border.boundingRect())
            # 切点仍由真实外轮廓确定，不能用扩张后的描边缩短路肩。
            rings = geometry.surface_rings(other_id)
            neighbor_cache[other_id] = (border, _BoundaryIndex(rings),
                                        (bbox.left(), bbox.top(), bbox.right(), bbox.bottom()))
        border, edges, bbox = neighbor_cache[other_id]
        pair = min(road.id, other.id), max(road.id, other.id)
        low_b, high_b = geometry.height_ranges[other.id]
        same_grade = max(high_a, high_b)-min(low_a, low_b) < HEIGHT_EPSILON-1e-9
        neighbors.append((other, border, edges, bbox, same_grade,
                          geometry.seams.get(pair, ())))
    own = paths[road.id]
    # 相邻跨度共享端点。只保留本路面上真正需要高度判断的投影。
    heights = {}

    def height(record, point):
        key = record.id, point
        if key not in heights:
            heights[key] = _projection(record, *point, projection_indexes)[0]
        return heights[key]

    for a, b in zip(original, original[1:]):
        x0, z0 = a
        x1, z1 = b
        length = hypot(x1-x0, z1-z0)
        if length <= _EPS:
            continue
        if x0 > x1:
            x0, x1 = x1, x0
        if z0 > z1:
            z0, z1 = z1, z0
        x0, x1, z0, z1 = x0-.1, x1+.1, z0-.1, z1+.1
        nearby = [entry for entry in neighbors
                  if entry[3][0] < x1 and entry[3][2] > x0
                  and entry[3][1] < z1 and entry[3][3] > z0]
        if not nearby:
            if not run:
                run.append(a)
            run.append(b)
            continue
        boundaries = [edge for _, _, edges, _, _, _ in nearby
                      for edge in edges.candidates(a, b, (x0, x1, z0, z1))]
        # 探测距离须超过圆角扩张量，避免把重合的外边界误判为内部接缝。
        normal = None
        for start, end in _edge_spans(a, b, boundaries):
            mx, mz = (start[0]+end[0])*.5, (start[1]+end[1])*.5
            middle = outward = None
            internal = False
            for other, border, _, bbox, pair_grade, seams in nearby:
                if not (bbox[0] <= mx <= bbox[2] and bbox[1] <= mz <= bbox[3]):
                    continue
                if middle is None:
                    middle = QPointF(mx, mz)
                surface = paths[other.id]
                if not (surface.contains(middle) or border.contains(middle)):
                    continue
                # 外侧只依赖本路段。首次命中邻路才需要探测，之后可复用。
                if outward is None:
                    if normal is None:
                        normal = QPointF(-(b[1]-a[1])*.1/length, (b[0]-a[0])*.1/length)
                    left, right = middle+normal, middle-normal
                    inside = own.contains(left)
                    if inside == own.contains(right):
                        break
                    outward = right if inside else left
                if not (surface.contains(outward) or border.contains(outward)):
                    continue
                # 所有插值高度都落在端点高度范围内。
                # 若整对地面道路已证明处于同一高度容差内，无须最近路段查询。
                # 兼容的共用节点即使位于坡上仍拥有原生核心，不能投影到两条分离中心线后判断高度。
                same_grade = pair_grade or any(mask.contains(middle) for mask in seams)
                if scene.height_reliable and not same_grade:
                    if any(abs(height(road, p)-height(other, p)) > HEIGHT_EPSILON
                           for p in (start, (mx, mz), end)):
                        continue
                internal = True
                break
            if internal:
                if run:
                    lines.append(tuple(run)); run = []
            else:
                if not run:
                    run.append(start)
                run.append(end)
    if run:
        lines.append(tuple(run))
    return tuple(lines)


def prepare_road_geometry(scene):
    paths = {}
    incidence = defaultdict(list)
    height_ranges = {road.id: (min(p.y for p in road.points), max(p.y for p in road.points))
                     for road in scene.roads}
    with perf_span(None, "roads.order.paths_index"):
        for road in scene.roads:
            if road.footprint is not None and len(road.footprint.points) >= 3:
                path = _path([(p.x, p.z) for p in road.footprint.points])
            else:
                stroke = QPainterPathStroker()
                stroke.setWidth(max(road.width, .1))
                stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
                stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                path = stroke.createStroke(_path([(p.x, p.z) for p in road.points], False))
            paths[road.id] = path
            incidence[road.start_node_id].append(road.id)
            incidence[road.end_node_id].append(road.id)
    with perf_span(None, "roads.order.junction_paints"):
        masks, seams = _junction_paint_masks(scene, paths, height_ranges)
    return RoadGeometry(scene, paths, height_ranges, incidence, masks, seams)


def _overlap_candidates(paths):
    """仅枚举矩形真正相交的路面对。保留源顺序，避免反向裁剪改变顶点顺序。"""
    import shapely as sh
    if len(paths) < 2:
        return
    ids = list(paths)
    bounds = [path.boundingRect() for path in paths.values()]
    rectangles = sh.box(*zip(*(box.getCoords() for box in bounds)))
    tree = sh.STRtree(rectangles)
    for start in range(0, len(ids), 512):
        left, right = tree.query(rectangles[start:start + 512])
        for i, j in zip(left.tolist(), right.tolist()):
            i += start
            if i < j and bounds[i].intersects(bounds[j]):
                yield ids[i], ids[j]


def build_road_order(scene, *, accurate=True, geometry=None):
    """返回完全覆盖的片段及局部绘制顺序；无法消除的循环仅在强连通组内取消分层。"""
    roads = scene.roads_by_id
    events = [(e.lower_segment_id, e.lower_distance,
               e.upper_segment_id, e.upper_distance) for e in scene.crossings
              if e.upper_y-e.lower_y > HEIGHT_EPSILON and scene.height_reliable]
    retain = not accurate and geometry is not None
    if geometry is None:
        geometry = prepare_road_geometry(scene)
    paths, paint_masks = geometry.paths, geometry.paint_masks
    overlap_samples = candidate_pairs = 0
    projection_indexes = {}
    with perf_span(None, "roads.order.overlaps"):
        if accurate and scene.height_reliable:
            for aid, bid in _overlap_candidates(paths):
                candidate_pairs += 1
                a, b = roads[aid], roads[bid]
                low_a, high_a = geometry.height_ranges[aid]
                low_b, high_b = geometry.height_ranges[bid]
                if max(high_a, high_b)-min(low_a, low_b) < HEIGHT_EPSILON-1e-9:
                    continue
                overlap = paths[aid].intersected(paths[bid])
                for ring in _rings(overlap):
                    # 顶点加内部边采样能发现宽重叠区域中的高度反转，而不只看中心。
                    samples = list(ring[:-1])
                    samples += [((p[0]+q[0])*.5, (p[1]+q[1])*.5)
                                for p, q in zip(ring, ring[1:])]
                    for x, z in samples:
                        ay, ad = _projection(a, x, z, projection_indexes)
                        by, bd = _projection(b, x, z, projection_indexes)
                        if abs(ay-by) <= HEIGHT_EPSILON:
                            continue
                        events.append((aid, ad, bid, bd) if ay < by else (bid, bd, aid, ad))
                        overlap_samples += 1
    with perf_span(None, "roads.order.rank_constraints"):
        # 事件位置只为去重而量化，不参与高度排序。
        events = sorted(set((a, round(ad, 5), b, round(bd, 5)) for a, ad, b, bd in events))
        cuts = {road.id: [] for road in scene.roads}

        def key(road_id, distance):
            from bisect import bisect_right
            return road_id, bisect_right(cuts[road_id], distance)

        nodes = [(road.id, 0) for road in scene.roads]
        constraints = {((a, 0), (b, 0)) for a, _, b, _ in events}
        ranks, cyclic = _ranks(nodes, constraints)
        if cyclic:
            roles = defaultdict(set)
            for a, ad, b, bd in events:
                roles[a].add((ad, 0))
                roles[b].add((bd, 1))
            # 只在连续冲突位置之间切分受阻道路，以消除空间上的循环顺序而不制造虚假高度。
            for road_id, _ in cyclic:
                samples = sorted(roles[road_id])
                cuts[road_id] = sorted(set((a+b)*.5 for (a, ar), (b, br)
                                           in zip(samples, samples[1:])
                                           if ar != br and b-a > .01))
            nodes = [(road.id, i) for road in scene.roads for i in range(len(cuts[road.id])+1)]
            constraints = {(key(a, ad), key(b, bd)) for a, ad, b, bd in events}
            ranks, cyclic = _ranks(nodes, constraints)
        if cyclic:
            for road_id, _ in cyclic:
                samples = sorted({distance for distance, _ in roles[road_id]})
                cuts[road_id] = [(a+b)*.5 for a, b in zip(samples, samples[1:]) if b-a > .01]
            nodes = [(road.id, i) for road in scene.roads for i in range(len(cuts[road.id])+1)]
            constraints = {(key(a, ad), key(b, bd)) for a, ad, b, bd in events}
            ranks, cyclic = _ranks(nodes, constraints)
    result = RoadOrder()
    skipped_cuts = []
    neighbor_cache = {}
    with perf_span(None, "roads.order.fragments_boundaries"):
        for road in scene.roads:
            bounds = [0.0, *cuts[road.id], road.length]
            remainder = paths[road.id]
            original = geometry.perimeter(road, retain) if road.footprint else ()
            boundaries = ()
            if original:
                boundaries = (_outer_boundaries(road, original, geometry, neighbor_cache, projection_indexes)
                              if accurate else (original,))
            pieces, actual_cuts = [], []
            start = 0.0
            for end in bounds[1:]:
                region = remainder
                if original and end != road.length:
                    try:
                        rings = geometry.surface_rings(road.id) if remainder is paths[road.id] else None
                        region, remainder = _split_surface(
                            remainder, road, start, end, projection_indexes, rings=rings)
                    except LocalRoadCutError as error:
                        skipped_cuts.append({'roadId': road.id, 'distance': end,
                                             'reason': error.reason})
                        continue
                if end != road.length:
                    actual_cuts.append(end)
                piece = RoadPiece(road, len(pieces), start, end)
                if original:
                    piece.rings = (geometry.surface_rings(road.id)
                                   if region is paths[road.id] else tuple(_rings(region)))
                    piece.boundaries = _clip_lines(boundaries, region, piece.rings) if cuts[road.id] else boundaries
                    if road.id in paint_masks:
                        piece.paints = geometry.paint(road, region, piece.boundaries, retain)
                pieces.append(piece)
                start = end
            cuts[road.id] = actual_cuts
            result.pieces[road.id] = pieces
    flat = {}
    if skipped_cuts:
        nodes = [(road_id, piece.index) for road_id, pieces in result.pieces.items() for piece in pieces]
    if skipped_cuts or cyclic:
        constraints = {(key(a, ad), key(b, bd)) for a, ad, b, bd in events}
        ranks, flat = _local_ranks(nodes, constraints)
    merged = set()
    for skipped in skipped_cuts:
        node = key(skipped['roadId'], skipped['distance'])
        piece = result.pieces[node[0]][node[1]]
        skipped.update(fragmentIndex=piece.index, start=piece.start, end=piece.end)
        merged.add(node)
    flat_groups = defaultdict(list)
    for road_id, pieces in result.pieces.items():
        for piece in pieces:
            node = road_id, piece.index
            piece.rank, piece.flat_group = ranks[node], flat.get(node)
            if node in merged or piece.flat_group is not None:
                # Qt 填充环可能通过回绕边连接孔洞；恢复片段对 GeoJSON 显式保留孔洞。
                surface = _path([])
                for ring in piece.rings:
                    surface.addPath(_path(ring))
                piece.polygons = _polygons(surface)
            if piece.flat_group is not None:
                flat_groups[piece.flat_group].append({'roadId': road_id, 'fragmentIndex': piece.index,
                                                     'start': piece.start, 'end': piece.end})
    result.diagnostics = {
        'version': VERSION, 'accurateIntersections': accurate, 'constraints': len(constraints),
        'overlapSamples': overlap_samples,
        'splitRoads': sum(bool(value) for value in cuts.values()),
        'fragments': len(nodes), 'ranks': max(ranks.values(), default=0)+1,
        'paintRegions': sum(len(piece.paints) for pieces in result.pieces.values() for piece in pieces),
        'status': 'degraded' if flat_groups else 'generated',
        'skippedCuts': skipped_cuts,
        'flatGroups': [{'id': group, 'pieces': sorted(pieces, key=lambda p: (p['roadId'], p['fragmentIndex']))}
                       for group, pieces in sorted(flat_groups.items())],
    }
    if (recorder := current_recorder()) is not None:
        recorder.set_counter("roads.order.bbox_pairs", candidate_pairs)
        for key, value in result.diagnostics.items():
            if isinstance(value, (int, float)):
                recorder.set_counter(f"roads.order.{key}", value)
    return result
