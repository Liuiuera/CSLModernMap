"""在限定的地理位移内对齐站位，保留绕行、换乘和闭环。"""

from collections import defaultdict
from functools import lru_cache
from math import dist, hypot

from shapely import STRtree
from shapely.geometry import LineString, LinearRing, Point

from ._geometry import compact, diagonal, encode, landmarks, variants


# Maximum move from the original schematic and minimum geographical arc/chord.
PROFILES = {"standard": (65, 1.45), "aggressive": (120, 1.90)}


def projected(p, axis, direction):
    dx, dz = direction
    t = round(((p[0] - axis[0]) * dx + (p[1] - axis[1]) * dz) / (dx * dx + dz * dz))
    return (axis[0] + dx * t, axis[1] + dz * t)


def heading(a, b):
    x, z = b[0] - a[0], b[1] - a[1]
    return max(((1, 0), (0, 1), (1, 1), (1, -1)), key=lambda d: abs(x * d[0] + z * d[1]) / hypot(*d))


def straight(a, b):
    x, z = abs(a[0] - b[0]), abs(a[1] - b[1])
    return a != b and (x == 0 or z == 0 or x == z)


@lru_cache(maxsize=32768)
def virtual(path):
    return len(encode(path)[1]) - 1


class BendLayout:
    def __init__(self, scene, origin, error, profile, allowed, check):
        self.scene = scene
        self.check = check
        self.profile = profile
        self.limit, self.ratio = PROFILES[profile]
        self.cs = self.scene["corridors"]
        self.stations = self.scene["stations"]
        self.vertices = self.scene["vertices"]
        self.pos = {n: tuple(v["oct"]) for n, v in self.vertices.items()}
        self.origin = origin
        self.centers = {n: tuple(s["oct"]) for n, s in self.stations.items()}
        self.frozen = {sid for l in scene["legs"] if "trace" in l for sid in l["stationIds"]} | scene["pinned"]
        self.incident = defaultdict(set)
        self.paths = [compact(c["oct"]) for c in self.cs]
        self.lines = [LineString(path) for path in self.paths]
        self.geo = [LineString(c["geo"]) for c in self.cs]
        self.error_limit = [deviation + self.limit for deviation in error]
        self.guides = []
        for i, c in enumerate(self.cs):
            self.incident[c["u"]].add(i)
            self.incident[c["v"]].add(i)
            a, b = self.geo[i].coords[0], self.geo[i].coords[-1]
            kind = (
                "loop"
                if c["u"] == c["v"]
                else "detour"
                if self.geo[i].length >= self.ratio * dist(a, b)
                else "ordinary"
            )
            self.guides.append(landmarks(c, kind))
        self.allowed = set(map(tuple, allowed))
        self.legs = [l for l in self.scene["legs"] if l["hops"]]
        self.serves = defaultdict(set)
        self.neighbors = defaultdict(set)
        for j, l in enumerate(self.legs):
            a, b = l["stationIds"]
            if a != b:
                self.neighbors[a].add(b)
                self.neighbors[b].add(a)
            for i, _ in l["hops"]:
                self.serves[i].add(j)
        self.reindex()

    def reindex(self):
        self.index = STRtree(self.lines)
        self.station_ids = list(self.centers)
        self.sites = STRtree([Point(self.centers[n]) for n in self.station_ids])

    def allowed_path(self, i, path):
        if len(path) < 2:
            return False
        line = LineString(path)
        if not line.is_simple or self.geo[i].hausdorff_distance(line) > self.error_limit[i]:
            return False
        c = self.cs[i]
        if c["u"] == c["v"] and (
            not line.is_ring or LinearRing(line.coords).is_ccw != LinearRing(c["geo"]).is_ccw
        ):
            return False
        if self.guides[i]:
            # Keep a source turn within the port displacement tolerated by the previous drawing.
            tol = max(2, dist(path[0], c["geo"][0]), dist(path[-1], c["geo"][-1])) + 0.71
            if any(line.distance(Point(p)) > tol for p in self.guides[i]):
                return False
        return True

    def options(self, i, a, b):
        old = self.paths[i]
        guides = self.guides[i]
        opts = set(variants((a, *guides, b)))
        if (a, b) == (old[0], old[-1]):
            opts.add(old)
        if len(old) > 2:
            for before in ("from", "to"):
                for after in ("from", "to"):
                    opts.add(
                        compact((*diagonal(a, old[1], before), *old[1:-1], *diagonal(old[-2], b, after)))
                    )
            if not guides:
                for p in old[1:-1]:
                    opts.update(variants((a, p, b)))
        return sorted(
            (p for p in opts if self.allowed_path(i, p)),
            key=lambda p: (virtual(p), len(p), self.geo[i].hausdorff_distance(LineString(p)), p),
        )

    def conflict(self, i, j, line, other):
        if not line.intersects(other):
            return False
        if line.relate_pattern(other, "1********"):
            return True
        a, b = self.cs[i], self.cs[j]
        return (
            (min(i, j), max(i, j)) not in self.allowed
            and {a["u"], a["v"]}.isdisjoint((b["u"], b["v"]))
            and self.geo[i].disjoint(self.geo[j])
        )

    def score(self, picked, affected, nearby):
        turns = []
        for j in nearby:
            points = []
            for i, fwd in self.legs[j]["hops"]:
                path = picked.get(i, self.paths[i])
                points.extend(path if fwd else reversed(path))
            turns.append(len(compact(points)) - 2)
        controls = sum(virtual(picked.get(i, self.paths[i])) for i in affected if self.cs[i]["lines"])
        bends = sum(len(picked.get(i, self.paths[i])) - 2 for i in affected)
        return (sum(n == 0 for n in turns), controls, sum(turns), bends), turns

    def attempt(self, moves, centers, forced=(), improve_alignment=False, reduce_virtual=False):
        affected = set(forced)
        for n, p in moves.items():
            if dist(self.origin[n], p) > self.limit:
                return False
            affected.update(self.incident[n])
        if not affected:
            return False
        proposed = self.pos | moves
        sites = self.centers | centers
        if len(set(proposed.values())) != len(proposed) or len(set(sites.values())) != len(sites):
            return False
        for sid, p in centers.items():
            if sid in self.frozen or any(
                p == q and n not in self.stations[sid]["platforms"] for n, q in proposed.items()
            ):
                return False
            station = Point(p)
            for j in self.index.query(station, predicate="intersects"):
                c = self.cs[j]
                if (
                    j not in affected
                    and c["lines"]
                    and {c["u"], c["v"]}.isdisjoint(self.stations[sid]["platforms"])
                ):
                    return False
        pairs = {tuple(sorted((sid, n))) for sid in centers for n in self.neighbors[sid]}
        gained = sum(
            straight(sites[a], sites[b]) - straight(self.centers[a], self.centers[b]) for a, b in pairs
        )
        if gained < 0 or (improve_alignment and gained == 0):
            return False
        opts = {}
        for i in sorted(affected):
            c = self.cs[i]
            a, b = proposed[c["u"]], proposed[c["v"]]
            paths = [compact((a, b))] if i in forced else self.options(i, a, b)
            opts[i] = []
            for path in paths:
                if i in forced and (not straight(a, b) or not self.allowed_path(i, path)):
                    continue
                line = LineString(path)
                if c["lines"]:
                    hit = {
                        self.station_ids[k] for k in self.sites.query(line, predicate="intersects")
                    } - centers.keys()
                    hit.update(sid for sid, p in centers.items() if line.intersects(Point(p)))
                    if any({c["u"], c["v"]}.isdisjoint(self.stations[sid]["platforms"]) for sid in hit):
                        continue
                if any(
                    j not in affected and self.conflict(i, j, line, self.lines[j])
                    for j in self.index.query(line, predicate="intersects")
                ):
                    continue
                opts[i].append((path, line))
            if not opts[i]:
                return False
        nearby = set().union(*(self.serves[i] for i in affected))
        (old_zero, old_v, old_turn, old_bends), old_legs = self.score({}, affected, nearby)
        order = sorted(opts, key=lambda i: (len(opts[i]), -len(self.serves[i]), i))
        chosen, drawn = {}, {}
        # Nearby parallel platforms occasionally need opposite elbow choices.
        # Limit only candidate search effort; every accepted arrangement is checked.
        budget = 100

        def choose(k):
            nonlocal budget
            if k == len(order):
                (zero, v, turn, bends), turns = self.score(chosen, affected, nearby)
                return (
                    v <= old_v
                    and all(a <= b for a, b in zip(turns, old_legs))
                    and (not reduce_virtual or v < old_v)
                    and (
                        gained > 0
                        or (zero, -v, -turn, -bends) > (old_zero, -old_v, -old_turn, -old_bends)
                    )
                )
            i = order[k]
            for path, line in opts[i]:
                if budget <= 0:
                    break
                budget -= 1
                if any(self.conflict(i, j, line, g) for j, g in drawn.items()):
                    continue
                chosen[i], drawn[i] = path, line
                if choose(k + 1):
                    return True
                del chosen[i], drawn[i]
            return False

        if not choose(0):
            return False
        self.pos.update(moves)
        self.centers.update(centers)
        for i, path in chosen.items():
            self.paths[i], self.lines[i] = path, drawn[i]
        self.reindex()
        return True

    def align_leg(self, l):
        hops = l["hops"]
        chain = [
            (self.cs[i]["u"], self.cs[i]["v"]) if f else (self.cs[i]["v"], self.cs[i]["u"])
            for i, f in hops
        ]
        nodes = [chain[0][0], *(b for a, b in chain)]
        if len(set(nodes)) != len(nodes):
            return
        endpoints = l["stationIds"]
        for end in (0, -1):
            other = -1 if end == 0 else 0
            for whole_leg in (True, False):
                coords = self.pos if whole_leg else self.centers
                seq = nodes if whole_leg else endpoints
                axis, p = coords[seq[end]], coords[seq[other]]
                d = heading(axis, p)
                # Restrict the angular change even on very short links.
                if dist(p, projected(p, axis, d)) > 0.22 * dist(axis, p):
                    continue
                moves, centers = {}, {}
                shared_port = False
                for n in seq:
                    a = coords[n]
                    b = projected(a, axis, d)
                    if a == b:
                        continue
                    ids = self.vertices[n]["stations"] if whole_leg else [n]
                    if not ids:
                        moves[n] = b
                        continue
                    if len(ids) != 1:
                        shared_port = True
                        break
                    (sid,) = ids
                    shift = (b[0] - a[0], b[1] - a[1])
                    cx, cz = self.centers[sid]
                    centers[sid] = (cx + shift[0], cz + shift[1])
                    for v in self.stations[sid]["platforms"]:
                        x, z = self.pos[v]
                        moves[v] = (x + shift[0], z + shift[1])
                if shared_port or not moves:
                    continue
                if whole_leg:
                    adjusted = [moves.get(n, self.pos[n]) for n in nodes]
                    if len(compact(adjusted)) != 2:
                        continue
                if self.attempt(
                    moves, centers, {i for i, _ in hops} if whole_leg else (), not whole_leg
                ):
                    return

    def run(self):
        unique = {}
        for l in self.legs:
            h = tuple((i, f) for i, f in l["hops"])
            rev = tuple((i, not f) for i, f in reversed(h))
            unique.setdefault(min(h, rev), l)
        for l in sorted(
            unique.values(), key=lambda l: (len(l["hops"]), l["line"], l["route"], l["leg"])
        ):
            self.check()
            self.align_leg(l)
        for i in sorted(
            range(len(self.cs)), key=lambda i: (-len(self.serves[i]), -len(self.paths[i]), i)
        ):
            self.check()
            if len(self.paths[i]) <= 2:
                continue
            self.simplify_one(i)
        if self.profile == "aggressive":
            for i, c in enumerate(self.cs):
                self.check()
                if c["lines"] and not self.guides[i] and virtual(self.paths[i]):
                    self.adjust_port(i)
        for i, c in enumerate(self.cs):
            c["oct"] = [list(p) for p in self.paths[i]]
        for n, v in self.vertices.items():
            v["oct"] = list(self.pos[n])
        for n, s in self.stations.items():
            s["oct"] = list(self.centers[n])
        return self.scene

    def adjust_port(self, i):
        # A small offset at a junction can clear another track that blocks both native elbows.
        c = self.cs[i]
        for n, other in ((c["u"], c["v"]), (c["v"], c["u"])):
            if len(self.vertices[n]["stations"]) > 1:
                continue
            x, z = self.pos[n]
            dx, dz = heading((x, z), self.pos[other])
            targets = {projected((x, z), self.pos[other], (dx, dz))}
            for step in (2, 8, 24, 48):
                for ax, az in ((0, 1), (1, 0), (1, 1), (1, -1)):
                    for sign in (-1, 1):
                        targets.add((x + sign * ax * step, z + sign * az * step))
            for a, b in sorted(targets, key=lambda p: (dist((x, z), p), p)):
                moves, centers = {n: (a, b)}, {}
                for sid in self.vertices[n]["stations"]:
                    cx, cz = self.centers[sid]
                    centers[sid] = (cx + a - x, cz + b - z)
                    for v in self.stations[sid]["platforms"]:
                        px, pz = self.pos[v]
                        moves[v] = (px + a - x, pz + b - z)
                if self.attempt(moves, centers, reduce_virtual=True):
                    return

    def simplify_one(self, i):
        c = self.cs[i]
        best = self.paths[i]
        old_score, old_legs = self.score({}, [i], self.serves[i])
        for path in self.options(i, best[0], best[-1]):
            if path == self.paths[i]:
                continue
            line = LineString(path)
            if c["lines"] and any(
                {c["u"], c["v"]}.isdisjoint(self.stations[self.station_ids[k]]["platforms"])
                for k in self.sites.query(line, predicate="intersects")
            ):
                continue
            if any(
                i != j and self.conflict(i, j, line, self.lines[j])
                for j in self.index.query(line, predicate="intersects")
            ):
                continue
            (z, v, t, b), turns = self.score({i: path}, [i], self.serves[i])
            oz, ov, ot, ob = old_score
            if (
                v <= ov
                and all(a <= b for a, b in zip(turns, old_legs))
                and (z, -v, -t, -b) > (oz, -ov, -ot, -ob)
            ):
                best, old_score, old_legs = path, (z, v, t, b), turns
        if best != self.paths[i]:
            self.paths[i], self.lines[i] = best, LineString(best)
            self.reindex()
