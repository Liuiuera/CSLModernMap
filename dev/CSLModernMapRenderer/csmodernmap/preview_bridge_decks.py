"""仅为高架分合流生成分段可拾取的桥面，显示高度由 Viewer 按地形计算。"""
from collections import defaultdict
from itertools import pairwise
import logging
from math import dist

import shapely as sh
from shapely.ops import split

from .performance import measured

_LOG = logging.getLogger(__name__)
_SNAP = .03


class _InvalidDeck(Exception):
    pass


_GEOMETRY_ERRORS = (_InvalidDeck, sh.errors.GEOSException, sh.errors.UnsupportedGEOSVersionError)


def _align(arms):
    """只在同一节点的不同路段间吸附，保留本路段自身的短边。"""
    refs = [(road, i) for road, ring in arms.items() for i in range(len(ring))]
    coords = [arms[road][i] for road, i in refs]
    points = sh.points(coords)
    pairs = sh.STRtree(points).query(points, predicate="dwithin", distance=_SNAP)
    for a, b in zip(*pairs):
        if a >= b:
            continue
        road, i = refs[a]
        other, j = refs[b]
        if road != other:
            arms[other][j] = arms[road][i]
    for ring in arms.values():
        ring[:] = [p for i, p in enumerate(ring) if p != ring[i-1]]
        if len(ring) < 3:
            raise _InvalidDeck("collapsed footprint")


def _surface(pieces):
    # 单纯检查并集连通仍可能接受重叠、针孔或只在一个点接触的桥面。
    surface = sh.union_all(pieces)
    if surface.geom_type != "Polygon" or surface.interiors or sum(sh.area(pieces)) - surface.area > 1e-5:
        raise _InvalidDeck("gap or overlap")
    return surface


def _seams(node, bridges, arms, polygons):
    b = bridges[0]
    center = sh.Point(b["points"][0 if b["start"] == node else -1][::2])
    width = min(b["width"] for b in bridges)
    surface = _surface([polygons[i] for i in arms])
    if not surface.contains(center) or surface.boundary.distance(center) < width * .25:
        raise _InvalidDeck("incomplete junction center")
    edges = {(a, b): road for road, ring in arms.items() for a, b in pairwise(ring + ring[:1])}
    seams = {(a, b) for a, b in edges if (b, a) in edges}
    neighbors = defaultdict(set)
    for a, b in seams:
        if dist(a, b) > .1:
            neighbors[edges[a, b]].add(edges[b, a])
    # 两侧必须逐边对应，否则三角剖分时会留下 T 形裂缝。
    outer_length = sum(dist(*e) for e in edges.keys() - seams)
    if any(len(neighbors[road]) < 2 for road in arms) or abs(outer_length - surface.length) > 1e-5:
        raise _InvalidDeck("unmatched edges")
    return seams


def _cap(ring, point, width):
    # 普通桥段的接口。CS1 可能在横断面中间额外写入一个节点。
    i = min(range(len(ring)), key=lambda k: dist(ring[k], point))
    if (len(ring) > 3 and dist(ring[i], point) < .1
            and abs(dist(ring[i-1], ring[(i+1) % len(ring)]) - width) < .3*width):
        ring = ring[:i] + ring[i+1:]
    candidates = []
    for a, b in pairwise(ring + ring[:1]):
        mid = ((a[0]+b[0])/2, (a[1]+b[1])/2)
        offset = dist(mid, point)
        if offset < .8*width and abs(dist(a, b)-width) < .3*width:
            candidates.append((offset, (a, b)))
    return (ring, min(candidates)[1]) if candidates else None


def _deck(bridge, ring, polygon, seams, group, cap, start):
    pieces = []
    boundary = cap[1] if cap else None
    if start is not None:
        ring, boundary, strip = _splice(bridge, start, ring, seams, polygon)
        pieces.append(strip)

    # 只简化外缘，固定接缝和普通桥段接口。长边取样间距与 bridgeSections 一致。
    fixed = {i for i, edge in enumerate(pairwise(ring + ring[:1])) if edge == boundary or edge in seams}
    locked = sorted(fixed | {(i+1) % len(ring) for i in fixed})
    vertices, inner = [], []
    loop = ring + ring
    for i, j in pairwise(locked + [locked[0]+len(ring)]):
        if i in fixed:
            inner.append(len(vertices))
            vertices.append(ring[i])
        else:
            arc = sh.LineString(loop[i:j+1]).simplify(.1)
            vertices.extend(list(arc.segmentize(10).coords)[:-1])
    polygon = sh.Polygon(vertices)
    if not polygon.is_valid:
        raise _InvalidDeck("invalid simplified ring")
    # 约束三角剖分保留每一条公共边，并避免沿长弯道切出跨越整段的狭长三角形。
    faces = sh.constrained_delaunay_triangles(polygon)
    index = {p: i for i, p in enumerate(vertices)}
    coords = sh.get_coordinates(faces).reshape(-1, 4, 2)
    triangles = [index[x, z] for x, z in coords[:, :3].reshape(-1, 2).tolist()]
    if len(triangles) != 3*(len(vertices)-2):
        raise _InvalidDeck("incomplete triangulation")
    deck = dict(group=group, ring=vertices, inner=inner, triangles=triangles)
    if cap:
        deck["cap"] = [cap[0], index[cap[1][0]]]
    elif start is not None:
        deck["splice"] = dict(index=index[boundary[0]], start=start)
    pieces.append(polygon)
    return deck, pieces


def _outline(bridge, roads):
    start = bridge["points"][0][::2]
    if all(dist(start, p[::2]) < .001 for p in bridge["points"][1:]):
        raise _InvalidDeck("collapsed centerline")
    footprint = roads[bridge["id"]].footprint
    if not footprint or len(footprint.points) < 3:
        raise _InvalidDeck("missing footprint")
    poly = sh.Polygon([(p.x, p.z) for p in footprint.points])
    if not poly.is_valid:
        raise _InvalidDeck("invalid footprint")
    poly = sh.orient_polygons(poly)
    return list(poly.exterior.coords)[:-1], poly


def _groups(nodes, forks):
    pending = set(nodes)
    while pending:
        group, members = set(), {}
        stack = [next(iter(pending))]
        while stack:
            node = stack.pop()
            if node not in pending:
                continue
            pending.remove(node)
            group.add(node)
            for b in forks[node]:
                members[b["id"]] = b
                stack.append(b["end"] if b["start"] == node else b["start"])
        yield group, members


def _sections(bridge, start):
    """与 Viewer 的 bridgeSections 共用断面间距和端部搭接量。此处仅计算平面位置。"""
    path = []
    for x, _, z in bridge["points"]:
        if not path or dist(path[-1], (x, z)) >= .001:
            path.append((x, z))
    line = sh.LineString(path if start else path[::-1])
    points = list(line.segmentize(10).coords)
    sections = []
    for i, (x, z) in enumerate(points):
        a, b = points[max(0, i-1)], points[min(i+1, len(points)-1)]
        if a == b:
            raise _InvalidDeck("reversed centerline")
        scale = bridge["width"] / (2 * dist(a, b))
        dx, dz = (b[0]-a[0])*scale, (b[1]-a[1])*scale
        if i == len(points)-1:
            x, z = x+.3*dx, z+.3*dz
        sections.append(((x-dz, z+dx), (x+dz, z-dx)))
    return line, sections


def _counterclockwise(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) > (b[1]-a[1])*(c[0]-a[0])


def _splice(bridge, start, ring, seams, polygon):
    # 在最后一条公共边之后切开。横断面必须完整穿过轮廓，且接回原路缘时不会急折。
    path, sections = _sections(bridge, start)
    protected = {p for edge in pairwise(ring + ring[:1]) if edge in seams for p in edge}
    extent = max(path.project(sh.Point(p)) for p in protected)
    width, length = bridge["width"], path.length
    candidates = []
    # 如果尾部已经折返，更靠近路口的切口也会保留这一段。
    for i in range(len(sections)-2, 0, -1):
        a, b = sections[i]
        if i+2 < len(sections):
            c, d = sections[i+1]
            e, f = sections[i+2]
            if not _counterclockwise(c, d, e) or not _counterclockwise(e, d, f):
                break
        mid = sh.Point((a[0]+b[0])/2, (a[1]+b[1])/2)
        s = path.project(mid)
        if s < extent + .25*width or s > length - .25*width:
            continue
        cutter = sh.LineString([(2*a[0]-b[0], 2*a[1]-b[1]), (2*b[0]-a[0], 2*b[1]-a[1])])
        cross = polygon.intersection(cutter)
        if (cross.geom_type != "LineString" or not .7*width < cross.length < 1.3*width
                or cross.distance(mid) > .001):
            continue
        u, v = cross.coords[0], cross.coords[-1]
        if dist(a, u) > dist(a, v):
            u, v = v, u
        shift = max(dist(a, u), dist(b, v))
        step = min(dist(a, sections[i+1][0]), dist(b, sections[i+1][1]))
        if step > 0 and shift <= min(.3*width, .05*step):
            candidates.append((round(shift/step, 3), abs(s-(extent+length)/2), i, cutter))

    # 先按相对偏移排序，同等条件下优先靠近中间的断面。只为可用切口构造尾部网格。
    for _, _, i, cutter in sorted(candidates):
        pieces = split(polygon, cutter)
        if len(pieces.geoms) != 2:
            continue
        head = next((p for p in pieces.geoms if protected.issubset(p.exterior.coords)), None)
        if head is None:
            continue
        outline = list(sh.orient_polygons(head).exterior.coords)[:-1]
        on_cut = {p for p in outline if cutter.distance(sh.Point(p)) < 1e-6}
        edges = [(u, v) for u, v in pairwise(outline + outline[:1]) if u in on_cut and v in on_cut]
        if len(edges) != 1:
            continue
        u, v = edges[0]
        # 轮廓逆时针排列，沿桥头到桥尾方向取左、右端点。三角形与 Viewer 绕序一致。
        c, d = sections[i+1]
        if not _counterclockwise(v, u, c) or not _counterclockwise(c, u, d):
            continue
        tail = [(v, u), *sections[i+1:]]
        strip = sh.Polygon([a for a, _ in tail] + [b for _, b in reversed(tail)])
        if not strip.is_valid:
            continue
        try:
            _surface([head, strip])
        except _InvalidDeck:
            continue
        return outline, (u, v), strip
    raise _InvalidDeck("no safe splice")


def _boundaries(groups, forks, incidence, rings):
    """完整组沿用全部端部。局部重建时，断头桥保留外缘，失败的分岔在桥内切开。"""
    ends, matched, unmatched = {}, {}, set()
    fixed = set()
    for nodes, members in groups:
        terminals, ordinary = set(), set()
        complete = True
        for i, b in members.items():
            start = b["start"] in nodes
            end = b["end"] if start else b["start"]
            if end in nodes:
                continue
            landing = b["groundEnd"] if start else b["groundStart"]
            ends[i] = b, end, start, landing
            if end in forks or (not landing and any("splice" in other.get("deck", {}) for other in incidence[end])):
                complete = False
                continue
            if not landing and len(incidence[end]) == 1:
                terminals.add(i)
            elif not landing:
                ordinary.add(end)
            match = _cap(rings[i], b["points"][-1 if start else 0][::2], b["width"])
            if match:
                matched[i] = match
            else:
                complete = False
                if not landing:
                    unmatched.add(end)
        if complete:
            fixed.update(ordinary)
        else:
            for i in terminals:
                del ends[i]

    # 优先保留完整组的接口。两侧都需局部重建时，任一侧缺少接口就一起切开。
    caps, cuts, rejected = {}, {}, set()
    for i, (b, end, start, landing) in ends.items():
        if i in matched and (end in fixed or end not in unmatched):
            ring, edge = matched[i]
            if ring is not rings[i]:
                rings[i][:] = ring
            caps[i] = end, edge
        elif not landing and (end in fixed or any("cap" in other.get("deck", {}) for other in incidence[end])):
            rejected.add(b["start"] if start else b["end"])
            _LOG.info("3D bridge %s using centerlines: incompatible end section", i)
        else:
            cuts[i] = start
    return caps, cuts, rejected


def _build_decks(active, forks, incidence, outlines):
    # 移除失败路口后，相邻桥段可能变为新的边界段，重新检查到边界稳定为止。
    while active:
        groups = list(_groups(active, forks))
        rings = {i: outlines[i][0].copy() for _, members in groups for i in members}
        junctions = {n: {b["id"]: rings[b["id"]] for b in forks[n]} for n in active}
        rejected = set()
        for n, arms in junctions.items():
            try:
                _align(arms)
            except _GEOMETRY_ERRORS as error:
                _LOG.info("3D bridge node %s using centerlines: %s", n, error)
                rejected.add(n)
        if rejected:
            active -= rejected
            continue
        caps, cuts, rejected = _boundaries(groups, forks, incidence, rings)
        for nodes, members in groups:
            # 一段桥可能连接两个分岔。吸附或端部匹配改过的轮廓只检查一次。
            polygons = {}
            for i, b in members.items():
                original, polygon = outlines[i]
                if rings[i] != original:
                    polygon = sh.Polygon(rings[i])
                    if not polygon.is_valid:
                        rejected.update(nodes.intersection((b["start"], b["end"])))
                        _LOG.info("3D bridge %s using centerlines: invalid snapped footprint", i)
                polygons[i] = polygon
            seams = set()
            for n in nodes - rejected:
                try:
                    seams.update(_seams(n, forks[n], junctions[n], polygons))
                except _GEOMETRY_ERRORS as error:
                    _LOG.info("3D bridge node %s using centerlines: %s", n, error)
                    rejected.add(n)
            if nodes & rejected:
                continue
            group, decks, surfaces = min(nodes), {}, {}
            for i, b in members.items():
                try:
                    decks[i], surfaces[i] = _deck(b, rings[i], polygons[i], seams, group, caps.get(i), cuts.get(i))
                except _GEOMETRY_ERRORS as error:
                    rejected.update(nodes.intersection((b["start"], b["end"])))
                    _LOG.info("3D bridge %s using centerlines: %s", i, error)
            for n in nodes - rejected:
                if not any(b["id"] in cuts for b in forks[n]):
                    continue
                try:
                    _surface([p for b in forks[n] for p in surfaces[b["id"]]])
                except _GEOMETRY_ERRORS as error:
                    _LOG.info("3D bridge node %s using centerlines: %s", n, error)
                    rejected.add(n)
            # 本轮成功的子组不再参与重算，裁剪时也可独立保留。
            if nodes.isdisjoint(rejected):
                for i, b in members.items():
                    b["deck"] = decks[i]
                active -= nodes
        active -= rejected


@measured("preview.bridge_junctions")
def attach_junction_decks(bridges, roads):
    incidence = defaultdict(list)
    for b in bridges:
        incidence[b["start"]].append(b)
        incidence[b["end"]].append(b)
    forks = {node: arms for node, arms in incidence.items() if len(arms) >= 3 and
             not any(b["groundStart"] if b["start"] == node else b["groundEnd"] for b in arms)}
    active, outlines = set(forks), {}
    for b in bridges:
        if b["start"] not in active and b["end"] not in active:
            continue
        try:
            outlines[b["id"]] = _outline(b, roads)
        except _GEOMETRY_ERRORS as error:
            active.difference_update((b["start"], b["end"]))
            _LOG.info("3D bridge %s using centerlines: %s", b["id"], error)
    _build_decks(active, forks, incidence, outlines)
