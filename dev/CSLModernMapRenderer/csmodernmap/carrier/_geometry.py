"""布置实体站台和轨道，按 RMP 原生 Diagonal 的两种折向编码。"""

from collections import Counter
from itertools import groupby, pairwise, product
from math import dist
import math

import numpy as np
import shapely as sh
from shapely import STRtree
from shapely.geometry import LineString, Point, box


def compact(points):
    path = []
    for p in points:
        p = tuple(p)
        if path and path[-1] == p:
            continue
        if len(path) >= 2:
            a, b = path[-2:]
            dx, dy = b[0] - a[0], b[1] - a[1]
            ex, ey = p[0] - b[0], p[1] - b[1]
            if dx * ey == dy * ex and dx * ex + dy * ey > 0:
                path.pop()
        path.append(p)
    return tuple(path)


def diagonal(a, b, turn):
    if turn == "to":
        return diagonal(b, a, "from")[::-1]
    dx, dy = b[0] - a[0], b[1] - a[1]
    step = min(abs(dx), abs(dy))
    mid = (b[0] - (step if dx > 0 else -step), b[1] - (step if dy > 0 else -step))
    return compact((a, mid, b))


def encode(path):
    # A native edge covers either one straight or two spans meeting at its own elbow.
    # Dynamic programming finds the fewest editable edges for this exact drawing.
    choices = {len(path) - 1: (0, None, None)}
    for i in reversed(range(len(path) - 1)):
        options = [(1 + choices[i + 1][0], i + 1, "from")]
        if i + 2 < len(path):
            for side in ("from", "to"):
                if diagonal(path[i], path[i + 2], side) == path[i : i + 3]:
                    options.append((1 + choices[i + 2][0], i + 2, side))
        choices[i] = min(options)
    points, turns = [path[0]], []
    i = 0
    while i < len(path) - 1:
        _, i, turn = choices[i]
        points.append(path[i])
        turns.append(turn)
    return points, turns


def variants(anchors):
    if any(a == b for a, b in pairwise(anchors)):
        return
    edges = [sorted({diagonal(a, b, t) for t in ("from", "to")}) for a, b in pairwise(anchors)]
    for parts in product(*edges):
        yield compact(p for part in parts for p in part)


def snap(p):
    return tuple(round(x) for x in p)


def landmarks(c, kind):
    if kind == "ordinary":
        return []
    pts = c["geo"]
    a, b = pts[0], pts[-1]
    if len(pts) < 3:
        return []
    if kind == "detour":
        chord = LineString((a, b)) if a != b else Point(a)
        return [snap(max(pts[1:-1], key=lambda p: chord.distance(Point(p))))]
    # Two well-separated source controls preserve the traversal order around a loop.
    far = max(range(1, len(pts) - 1), key=lambda i: dist(a, pts[i]))
    axis = LineString((a, pts[far]))
    other = max(range(1, len(pts) - 1), key=lambda i: axis.distance(Point(pts[i])))
    return [snap(pts[i]) for i in sorted((far, other))]


def grid(point):
    return round(point[0]), round(point[1])


def direction(a, b):
    return round(math.atan2(b[1] - a[1], b[0] - a[0]) / (math.pi / 4)) % 8


def schematic(curve, start, end, shift=0, alternate=False):
    # Preserve geographical turns, then choose the two possible shortest octilinear
    # elbows for each span jointly. Heading state penalizes gratuitous zigzags.
    simple = curve.simplify(min(85, max(3, curve.length * 0.045)), preserve_topology=False)
    interior = list(simple.coords)[1:-1]
    if shift:
        ds = [curve.project(Point(p)) for p in interior]
        # Two offset guides give close parallel tracks distinct ports while retaining
        # their common end node or their independently anchored platform positions.
        inset = min(curve.length / 3, max(2 * abs(shift), min(90, curve.length * 0.12)))
        ds = sorted({inset, *ds, curve.length - inset})
        interior = []
        for d in ds:
            p = curve.interpolate(d)
            a = curve.interpolate(max(0, d - 1))
            b = curve.interpolate(min(curve.length, d + 1))
            length = math.hypot(b.x - a.x, b.y - a.y)
            if length:
                interior.append((p.x - shift * (b.y - a.y) / length, p.y + shift * (b.x - a.x) / length))
    guides = [start, *(grid(p) for p in interior), end]
    guides = [p for p, _ in groupby(guides)]
    if len(guides) == 1:
        # An independent loop needs real interior anchors even when its endpoints coincide.
        for frac in (1 / 3, 2 / 3):
            guides.append(grid(curve.interpolate(frac, normalized=True).coords[0]))
        guides.append(end)
        guides = [p for p, _ in groupby(guides)]
    if len(guides) < 2:
        raise ValueError(f"Unrepresentable corridor at {start} (length {curve.length})")
    states = {None: (0, [guides[0]])}
    for a, b in pairwise(guides):
        following = {}
        for path in dict.fromkeys((diagonal(a, b, "to"), diagonal(a, b, "from"))):
            first, last = direction(*path[:2]), direction(*path[-2:])
            deviation = curve.distance(Point(path[1])) if len(path) == 3 else 0
            if alternate:
                deviation = -deviation
            for previous, (cost, prefix) in states.items():
                turn = 0 if previous is None else min((first - previous) % 8, (previous - first) % 8)
                value = cost + deviation + (0, 12, 30, 65, 120)[turn]
                if last not in following or value < following[last][0]:
                    following[last] = value, prefix + list(path[1:])
        states = following
    return compact(min(states.values(), key=lambda item: item[0])[1])


def place_corridors(corridors, snapped, positions, sites, spacing, check):
    geos = [LineString(c["geo"]) for c in corridors]
    geo_index = sh.STRtree(geos)
    allowed = [set(geo_index.query(g, predicate="intersects")) for g in geos]
    station_ids = list(positions)
    station_tree = sh.STRtree([Point(positions[s]) for s in station_ids])
    previous, drawn = [], []
    def place(i):
        check()
        c, curve = corridors[i], geos[i]
        index = sh.STRtree(drawn)
        own = sites[c["u"]] | sites[c["v"]]
        start, end = snapped[c["u"]], snapped[c["v"]]
        best = None
        delta = max(2, min(spacing / 6, curve.length / 12))

        def assess(path, displacement):
            line = LineString(path)
            foreign = sum(
                station_ids[j] not in own for j in station_tree.query(line, predicate="intersects")
            )
            overlays = extra = 0
            for j in index.query(line, predicate="intersects"):
                other = previous[j]
                hit = line.intersection(drawn[j])
                overlays += hit.length > 0
                if other not in allowed[i]:
                    shared = {c["u"], c["v"]} & {corridors[other]["u"], corridors[other]["v"]}
                    if (
                        not shared
                        or not hit.difference(sh.union_all([Point(snapped[n]) for n in shared])).is_empty
                    ):
                        extra += 1
            return (foreign, overlays, extra, displacement, len(path)), path, line

        for shift in (0, delta, -delta, 2 * delta, -2 * delta, 4 * delta, -4 * delta):
            for alternate in (False, True):
                path = schematic(curve, start, end, shift, alternate)
                candidate = assess(path, abs(shift))
                if best is None or candidate[0] < best[0]:
                    best = candidate
                if best[0][:3] == (0, 0, 0):
                    break
            if best[0][:3] == (0, 0, 0):
                break
        if best[0][1]:
            path = best[1]
            for k, (a, b) in enumerate(pairwise(path)):
                segment = LineString([a, b])
                if not any(
                    segment.intersection(drawn[j]).length
                    for j in index.query(segment, predicate="intersects")
                ):
                    continue
                normal = int(np.sign(a[1] - b[1])), int(np.sign(b[0] - a[0]))
                for offset in (1, -1, 3, -3, 8, -8):
                    dx, dy = (offset * n for n in normal)
                    via = [(a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy)]
                    candidate = assess(compact((*path[: k + 1], *via, *path[k + 1 :])), abs(offset))
                    if candidate[2].is_simple and candidate[0] < best[0]:
                        best = candidate
        c["oct"] = best[1]
        c["geo"] = [
            [round(x, 6), round(y, 6)] for x, y in curve.simplify(0.5, preserve_topology=False).coords
        ]
        c["lines"].sort()
        drawn.append(best[2])
        previous.append(i)

    for i in sorted(range(len(corridors)), key=lambda i: (-len(corridors[i]["lines"]), -geos[i].length, i)):
        place(i)


def station_slots(stations, spacing, pinned):
    slots = dict(pinned)
    for sid, s in sorted(stations.items()):
        if sid in slots:
            continue
        x, y = grid(s["xyz"])
        ring = 0
        while True:
            candidates = [
                (x + i * spacing, y + j * spacing)
                for i in range(-ring, ring + 1)
                for j in range(-ring, ring + 1)
                if max(abs(i), abs(j)) == ring
            ]
            available = [
                p for p in candidates if all(math.dist(p, v) >= spacing for v in slots.values())
            ]
            if available:
                slot = min(available, key=lambda p: (math.dist(p, (x, y)), p))
                break
            ring += 1
        slots[sid] = slot
    return slots


def shape_class(c):
    curve = LineString(c["geo"])
    a, b = curve.coords[0], curve.coords[-1]
    if c["u"] == c["v"]:
        return "loop"
    return "detour" if curve.length >= 1.45 * dist(a, b) else "ordinary"


def candidates(c, contact):
    old = compact(c["oct"])
    a, b = old[0], old[-1]
    kind = shape_class(c)
    guides = landmarks(c, kind)
    curve = LineString(c["geo"])
    paths = {old}
    if guides:
        paths.update(variants([a, *guides, b]))
    else:
        paths.update(variants([a, b]))
    # Local alternatives reuse old corners or a measured location along the source
    # curve. They give closely spaced corridors different exit directions.
    via = set(old[1:-1])
    via.update(snap(curve.interpolate(f, normalized=True).coords[0]) for f in (0.25, 0.5, 0.75))
    if contact and not guides:
        # A small change of heading near a fixed port can clear a neighbouring track.
        for step in {max(2, min(60, round(curve.length * f))) for f in (0.04, 0.16)}:
            for x, y in (a, b):
                via.update(
                    (x + step * dx, y + step * dy)
                    for dx, dy in product((-1, 0, 1), repeat=2)
                    if dx or dy
                )
    if not guides:
        for p in via:
            paths.update(variants([a, p, b]))
    elif len(guides) == 1:
        for p in via:
            controls = sorted([p, guides[0]], key=lambda q: curve.project(Point(q)))
            paths.update(variants([a, *controls, b]))
    # Keep the old path available while reducing its bends at collision hot spots.
    for i in range(len(old) - 2):
        for j in range(i + 2, len(old)):
            if old[i] == old[j]:
                continue
            for middle in variants([old[i], old[j]]):
                paths.add(compact((*old[:i], *middle, *old[j + 1 :])))

    def eligible(path):
        if path == old:
            return True
        line = LineString(path)
        if not line.is_simple:
            return False
        if guides:
            # A shortcut must still visit each major geographical turn. Tolerance
            # only accounts for the baseline's rounding and displaced station slots.
            tolerance = max(2, *(dist(x, y) for x, y in zip((a, b), (c["geo"][0], c["geo"][-1]))))
            if any(line.distance(Point(p)) > tolerance for p in guides):
                return False
            if kind == "loop" and not line.is_ring:
                return False
        return True

    return [p for p in sorted(paths) if len(p) >= 2 and eligible(p)]


def simplify_corridors(scene, check):
    cs = scene["corridors"]
    source = [LineString(c["geo"]) for c in cs]
    paths = [compact(c["oct"]) for c in cs]
    drawn = [LineString(p) for p in paths]
    old_tree = STRtree(drawn)

    def unrelated(i, j):
        return {cs[i]["u"], cs[i]["v"]}.isdisjoint((cs[j]["u"], cs[j]["v"])) and source[i].disjoint(
            source[j]
        )

    baseline = {
        tuple(sorted((int(i), int(j))))
        for i, j in zip(*old_tree.query(drawn, predicate="intersects"))
        if i < j and unrelated(i, j)
    }
    hotspots = {i for pair in baseline for i in pair}
    station_list = list(scene["stations"].values())
    stations = STRtree([Point(s["oct"]) for s in station_list])
    options, envelopes = [], []
    for i, c in enumerate(cs):
        check()
        rows = []
        for path in candidates(c, i in hotspots):
            line = LineString(path)
            if c["lines"] and any(
                {c["u"], c["v"]}.isdisjoint(station_list[j]["platforms"])
                for j in stations.query(line, predicate="intersects")
            ):
                continue
            rows.append((path, line, source[i].hausdorff_distance(line)))
        options.append(rows)
        bounds = [g.bounds for _, g, _ in rows] or [drawn[i].bounds]
        envelopes.append(
            box(
                min(b[0] for b in bounds),
                min(b[1] for b in bounds),
                max(b[2] for b in bounds),
                max(b[3] for b in bounds),
            )
        )
    tree = STRtree(envelopes)
    neighbors = [sorted(int(j) for j in tree.query(g) if j != i) for i, g in enumerate(envelopes)]
    separate = [{j for j in ns if unrelated(i, j)} for i, ns in enumerate(neighbors)]
    # Successive directed hops tell which ports a passenger actually traverses.
    # Weight repeated traversals; a junction with several exits has no single tangent.
    transitions = [Counter() for _ in cs]
    for leg in scene["legs"]:
        for (i, forward), (j, following) in pairwise(leg["hops"]):
            if i != j:
                transitions[i][forward, j, not following] += 1
                transitions[j][not following, i, forward] += 1

    def outward(path, end):
        a, b = (path[-1], path[-2]) if end else (path[0], path[1])
        return ((b[0] > a[0]) - (b[0] < a[0]), (b[1] > a[1]) - (b[1] < a[1]))

    compass = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]

    def junction_cost(i, path):
        total = 0
        for (end, other, other_end), count in transitions[i].items():
            d = abs(compass.index(outward(path, end)) - compass.index(outward(paths[other], other_end)))
            turn = abs(4 - d)
            total += count * (0, 1, 3, 7, 12)[turn]
        return total

    order = sorted(range(len(cs)), key=lambda i: (-len(cs[i]["lines"]), -len(paths[i]), i))
    # Prefer the geographically closer family of shapes before comparing port
    # headings. Within about 5% of the source length, smoother through-runs win.
    while True:
        changed = False
        for i in order:
            check()
            local = STRtree([drawn[j] for j in neighbors[i]])
            best, choice = None, None
            for path, line, error in options[i]:
                contacts = served = 0
                for k in local.query(line, predicate="intersects"):
                    j = neighbors[i][k]
                    if line.relate_pattern(drawn[j], "1********"):
                        break
                    if j in separate[i]:
                        if (min(i, j), max(i, j)) not in baseline:
                            break
                        contacts += 1
                        served += bool(cs[i]["lines"] and cs[j]["lines"])
                else:
                    band = int(error / max(3, 0.05 * source[i].length))
                    score = (
                        served,
                        contacts,
                        len(path),
                        band,
                        junction_cost(i, path),
                        error,
                        path != paths[i],
                    )
                    if best is None or score < best:
                        best, choice = score, (path, line)
            if choice is not None and choice[0] != paths[i]:
                paths[i], drawn[i] = choice
                changed = True
        if not changed:
            return paths
