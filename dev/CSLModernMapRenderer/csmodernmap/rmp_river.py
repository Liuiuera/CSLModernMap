"""RMP 八向格网与涉水岸线协调布局（river 方案）。"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from itertools import combinations
import logging
import math

import numpy as np
import shapely as sh

from .schematic_water import water_surface

LOG = logging.getLogger(__name__)

UNIT = 120.0
STEP = 4


def _path(a, b, flip):
    """与 RMP diagonal 倒角前一致的两段折线。"""
    d = b - a
    diag = np.sign(d) * np.min(np.abs(d), axis=-1, keepdims=True)
    return np.stack((a, np.where(np.asarray(flip)[..., None], a + diag, b - diag), b), axis=-2)


def _tangent(paths):
    d = np.diff(paths, axis=-2)
    a, b = d[..., 0, :], d[..., 1, :]
    a = np.where((np.abs(a).sum(-1) < 1e-7)[..., None], b, a)
    return np.sign(np.round(a, 6))


def _signature(g):
    return sorted(int(p) for p in sh.get_num_interior_rings(sh.get_parts(g)))


def _sqdist(a, b):
    diff = a[:, None, :] - b[None, :, :]
    return np.sum(diff * diff, axis=-1)


def _cdist(a, b):
    return np.sqrt(_sqdist(a, b))


def _flow(points, start, delta, steps=8):
    y = points.copy()
    for t in range(steps):
        r2 = _sqdist(y, start + delta * (t / steps)) / UNIT**2
        weights = 1.0 / (r2 + 0.018) ** 1.45
        y += (weights @ delta) / (steps * (0.65 + weights.sum(axis=1, keepdims=True)))
    return y


class _Network:
    def __init__(self, stations, chains, anchors, wet, legs, track_water, facility_stations, water_geom):
        self.stations = stations
        self.chains = chains
        self.anchors = anchors
        self.wet = wet
        self.legs = legs
        self.track_water = track_water
        self.facility_stations = facility_stations
        self.water_geom = water_geom

        self.index = {r["id"]: i for i, r in enumerate(stations)}
        self.raw = np.array([[r["x"], r["y"]] for r in stations], dtype=float)
        self.lines = defaultdict(set)
        self.through = set()
        for key, line_chains in chains.items():
            for chain in line_chains:
                c = [self.index[s] for s in chain if s in self.index]
                for a, b in zip(c, c[1:]):
                    if a != b:
                        self.lines[tuple(sorted((a, b)))].add(int(key))
                if len(c) >= 3 and c[0] == c[-1]:
                    c = c + [c[1]]
                for a, b, j in zip(c, c[1:], c[2:]):
                    if a != j:
                        self.through.add((min(a, j), b, max(a, j)))
        self.edges = np.array(sorted(self.lines), dtype=int).reshape(-1, 2)
        self.adj = defaultdict(list)
        for k, (i, j) in enumerate(self.edges):
            self.adj[i].append((j, k))
            self.adj[j].append((i, k))
        if len(self.edges):
            a, b = self.edges.T
            lengths = np.linalg.norm(self.raw[b] - self.raw[a], axis=1)
            pos = lengths[lengths > 1e-6]
            self.median = float(np.median(pos)) if len(pos) else 1.0
        else:
            self.median = 1.0
        self.ref = self.raw / self.median
        self.default = np.array([stations[i]["id"] > stations[j]["id"] for i, j in self.edges], dtype=bool)

    def smooth(self):
        eye = np.eye(len(self.ref))
        a, b = self.edges.T
        incidence = eye[b] - eye[a]
        d = incidence @ self.ref
        length = np.maximum(np.linalg.norm(d, axis=1)[:, None], 1e-6)
        desired = np.clip(length**0.22, 0.78, 1.6)
        turns = np.array([eye[i] + eye[k] - 2 * eye[j] for i, j, k in sorted(self.through)]).reshape(-1, len(eye))
        system = 0.36 * eye + incidence.T @ incidence + 0.19 * turns.T @ turns
        x = self.ref
        for weight in np.linspace(0.25, 0.96, 10):
            v = incidence @ x
            angle = np.rint(np.arctan2(v[:, 1], v[:, 0]) * 4 / np.pi) * np.pi / 4
            unit = np.column_stack((np.cos(angle), np.sin(angle)))
            target = desired * (weight * unit + (1 - weight) * d / length)
            x = np.linalg.solve(system, 0.36 * self.ref + incidence.T @ target)
        return x

    def lattice(self, seed, sweeps=5, river=None, check=None):
        ref = self.ref * STEP
        x = np.rint(seed * STEP)
        flip = self.default.copy()
        edges = self.edges
        a, b = edges.T
        paths = _path(x[a], x[b], flip)
        order = sorted(range(len(x)), key=lambda i: -len(self.adj[i]))
        for sweep in range(sweeps):
            if check is not None:
                check()
            radius = 3 if sweep == 0 else 2
            shifts = np.array(sorted(
                ((u, v) for u in range(-radius, radius + 1) for v in range(-radius, radius + 1)),
                key=lambda p: p[0] ** 2 + p[1] ** 2,
            ))
            changed = False
            for i in order[::1 if sweep % 2 == 0 else -1]:
                if not self.adj[i]:
                    continue
                nbr, ids = np.array(self.adj[i]).T
                choices = np.vstack((x[i] + shifts, np.rint(ref[i])))
                other = np.arange(len(x)) != i
                nearest = _cdist(choices, x[other]).min(axis=1)
                cost = 0.055 * np.sum((choices - ref[i]) ** 2, axis=1)
                cost += 4 * np.maximum(0, 2.7 - nearest) ** 2 + (nearest < 1) * 1e6
                if river is not None:
                    cost += river.station(i, choices)
                fixed = np.where((a != i) & (b != i))[0]
                if len(fixed):
                    graph = sh.STRtree(sh.linestrings(paths[fixed]))
                    cost += np.bincount(
                        graph.query(sh.points(choices), predicate="dwithin", distance=0.65)[0],
                        minlength=len(cost),
                    ) * 16
                else:
                    graph = None
                stations_tree = sh.STRtree(sh.points(x))
                ports = []
                options = []
                for j, _ in self.adj[i]:
                    p = _path(
                        np.repeat(choices, 2, axis=0),
                        np.broadcast_to(x[j], (2 * len(choices), 2)),
                        np.tile([False, True], len(choices)),
                    )
                    segs = sh.linestrings(p)
                    u, v = _tangent(p), _tangent(p[:, ::-1])
                    lengths = sh.length(segs)
                    s = 0.21 * (lengths - STEP) ** 2 + (np.any(u != -v, axis=1)) * 1.45
                    if river is not None:
                        s += river.route(i, j, p)
                    d = (x[j] - p[:, 0]) @ (ref[j] - ref[i])
                    s += 6 * (d <= 0)
                    r, t = stations_tree.query(segs, predicate="dwithin", distance=0.62)
                    s += np.bincount(r[(t != i) & (t != j)], minlength=len(s)) * 32
                    if graph is not None:
                        r, t = graph.query(segs, predicate="intersects")
                        f = fixed[t]
                        mask = (a[f] != j) & (b[f] != j)
                        s += np.bincount(r[mask], minlength=len(s)) * 9
                    for h, e in self.adj[j]:
                        if h == i:
                            continue
                        q = _tangent(paths[e] if j < h else paths[e, ::-1])
                        s += np.all(v == q, axis=1) * 35
                        if (min(i, h), j, max(i, h)) in self.through:
                            s += np.any(v != -q, axis=1) * 1.5
                    ports.append(u.reshape(-1, 2, 2))
                    options.append(s.reshape(-1, 2))
                bits = np.argmin(options, axis=2)
                ix = np.arange(len(cost))
                pair = {}
                for m, j in enumerate(nbr):
                    for n_idx, h in enumerate(nbr[:m]):
                        u, v = ports[m][:, :, None], ports[n_idx][:, None, :]
                        penalty = np.all(u == v, axis=-1) * 35.0
                        if (min(j, h), i, max(j, h)) in self.through:
                            penalty += np.any(u != -v, axis=-1) * 1.5
                        pair[m, n_idx] = penalty
                if len(nbr) <= 4:
                    comb = np.arange(1 << len(nbr))[:, None] >> np.arange(len(nbr)) & 1
                    score = sum(opt[:, comb[:, m]] for m, opt in enumerate(options))
                    for (m, n_idx), pen in pair.items():
                        score += pen[:, comb[:, m], comb[:, n_idx]]
                    best = score.argmin(axis=1)
                    cost += score[ix, best]
                    bits = comb[best].T
                else:
                    for _ in range(2):
                        for m, opt in enumerate(options):
                            score = opt.copy()
                            for (u, v), pen in pair.items():
                                if m == u:
                                    score += pen[ix, :, bits[v]]
                                if m == v:
                                    score += pen[ix, bits[u], :]
                            bits[m] = score.argmin(axis=1)
                    cost += sum(opt[ix, bits[m]] for m, opt in enumerate(options))
                    for (m, n_idx), pen in pair.items():
                        cost += pen[ix, bits[m], bits[n_idx]]
                winner = int(cost.argmin())
                new = np.logical_xor(bits[:, winner], nbr < i)
                changed |= winner != 0 or bool(np.any(new != flip[ids]))
                x[i], flip[ids] = choices[winner], new
                paths[ids] = _path(x[a[ids]], x[b[ids]], new)
            if not changed:
                break
        if len(np.unique(x, axis=0)) != len(x):
            raise ValueError("lattice station collision")
        return x / STEP, flip


def _expand_corridors(n: _Network):
    tracks = defaultdict(list)
    for key, legs in n.legs.items():
        for stops, segments in legs:
            if len(stops) != 2 or stops[0] == stops[1] or len(segments) < 2:
                continue
            if stops[0] not in n.index or stops[1] not in n.index:
                continue
            for t in (1, -1):
                u, v = stops[::t]
                tracks[u].append((key, v, segments[::t]))
    runs = defaultdict(set)
    for u, rows in tracks.items():
        for (k, v, p), (h, w, q) in combinations(rows, 2):
            if k == h or v == w:
                continue
            common = []
            for i, j in zip(p, q):
                if i != j:
                    break
                common.append(i)
            if len(common) >= 2:
                runs[u, tuple(common)].update([(k, v), (h, w)])
    if not runs:
        return n, {}
    stations = deepcopy(n.stations)
    chains = deepcopy(n.chains)
    detail = {}
    taken = set()
    for num, ((u, segments), exits) in enumerate(sorted(runs.items())):
        ident = f"branch_{num}"
        origin = n.raw[n.index[u]]
        ends = np.array([n.raw[n.index[v]] for _, v in sorted(exits)])
        estimate = 0.54 * origin + 0.46 * ends.mean(axis=0)
        stations.append({
            "id": ident, "x": float(estimate[0]), "y": float(estimate[1]),
            "name": "", "transfer": False, "name_source": "unknown", "virtual": True,
        })
        for k, v in sorted(exits):
            ref = (k, tuple(sorted((u, v))))
            if ref in taken:
                return n, {}
            taken.add(ref)
            found = 0
            for c in chains.get(k, ()):
                for i in range(len(c) - 2, -1, -1):
                    if {c[i], c[i + 1]} == {u, v}:
                        c.insert(i + 1, ident)
                        found += 1
            if found != 1:
                return n, {}
        detail[ident] = {"root": u, "segments": list(segments), "exits": [list(p) for p in sorted(exits)]}
    expanded = _Network(
        stations, chains, n.anchors, n.wet, n.legs, n.track_water, n.facility_stations, n.water_geom
    )
    return expanded, detail


def _track_refs(source: _Network):
    relations = defaultdict(set)
    for k, values in source.track_water.items():
        for (stops, _), value in zip(source.legs.get(k, ()), values):
            if value is None or 1 < value < 20 or len(stops) != 2:
                continue
            if stops[0] not in source.index or stops[1] not in source.index:
                continue
            u, v = sorted((source.index[stops[0]], source.index[stops[1]]))
            if u != v:
                relations[u, v].add(value >= 20)
    return {key: next(iter(v)) for key, v in relations.items() if len(v) == 1}


class _River:
    def __init__(self, source: _Network, n: _Network):
        self.refs = _track_refs(source)
        self.wet = [source.wet.get(k, False) for k in source.index]
        self.g = sh.transform(source.water_geom, lambda p: p * STEP / n.median)
        sh.prepare(self.g)
        self.t = np.linspace(0.04, 0.96, 12)[None, :, None]

    def station(self, i, choices):
        if i >= len(self.wet):
            return 0
        return 9 * (sh.contains_xy(self.g, *choices.T) != self.wet[i])

    def route(self, i, j, p):
        key = (min(i, j), max(i, j))
        if key not in self.refs:
            return 0
        q = (p[:, :-1, None, :] * (1 - self.t) + p[:, 1:, None, :] * self.t).reshape(len(p), -1, 2)
        hits = sh.contains_xy(self.g, q[:, :, 0], q[:, :, 1]).any(axis=1)
        return 6 * (hits != self.refs[key])


def _warp_water(source: _Network, x, deform=True):
    ref = source.water_geom
    if ref is None or ref.is_empty:
        return ref, 0.0
    base = sh.transform(ref, lambda p: p * (UNIT / source.median))
    if not deform or base.is_empty:
        return base, 0.0
    anchor = np.array([source.anchors[k] for k in source.index], dtype=float) * (UNIT / source.median)
    wet = np.array([source.wet.get(k, False) for k in source.index], dtype=bool)
    points = sh.points(x)
    mesh = sh.segmentize(base, 12)
    shape_sig = _signature(base)

    def score(g):
        wrong = np.count_nonzero(sh.contains(g, points) != wet)
        near = np.maximum(0, 10 - sh.distance(g.boundary, points)).sum() / 10
        return 10 * wrong + near

    best = (score(base) + 2, 0.0, base)
    for strength in (1.0, 0.72, 0.42):
        test = sh.transform(mesh, lambda p: _flow(p, anchor, (x - anchor) * strength))
        if not test.is_valid or _signature(test) != shape_sig:
            continue
        test = test.simplify(1.35, preserve_topology=True)
        if _signature(test) != shape_sig or not (0.7 < test.area / base.area < 1.3):
            continue
        cost = score(test) + 2 * (1 - strength)
        if cost < best[0]:
            best = (cost, strength, test)
        if cost < 1:
            break
    return best[2], best[1]


def _clear_banks(g, x, wet):
    if g is None or g.is_empty:
        return g
    sig = _signature(g)
    pts = sh.points(x)
    area = g.area

    def loss(surface):
        wrong = sh.contains(surface, pts) != wet
        d = sh.distance(surface.boundary, pts)
        return np.where(wrong, 100 + d, np.maximum(0, 8 - d))

    for _ in range(4):
        before = loss(g)
        if not before.any():
            break
        for i in np.argsort(-before):
            if not before[i] or wet[i]:
                continue
            q = np.array(sh.shortest_line(pts[i], g.boundary).coords[-1])
            v = x[i] - q
            length = np.linalg.norm(v)
            if length < 1e-7:
                continue
            move = (length + 10 if g.contains(pts[i]) else length - 10) * v / length
            radius = max(24.0, float(np.linalg.norm(move)) * 1.55)

            def push(p):
                w = np.exp(-np.sum((p - q) ** 2, axis=1) / radius**2)
                return p + w[:, None] * move

            trial = sh.transform(sh.segmentize(g, 10), push).simplify(0.55, preserve_topology=True)
            if trial.is_valid and _signature(trial) == sig and 0.8 < trial.area / area < 1.2:
                after = loss(trial)
                if after.sum() + 0.01 < before.sum():
                    g, before = trial, after
    return g


def _finish_water(g, x):
    if g is None or g.is_empty:
        return g
    pts = sh.points(x)
    for radius in (5.0, 3.0, 1.5):
        trial = g.buffer(radius).buffer(-1.8 * radius).buffer(radius).simplify(0.48)
        if (
            trial.is_valid
            and _signature(trial) == _signature(g)
            and trial.symmetric_difference(g).area < 0.085 * g.area
            and np.all(sh.contains(trial, pts) == sh.contains(g, pts))
        ):
            return trial
    return g


def _crossing_errors(source: _Network, n: _Network, x, flip, g, detail):
    refs = _track_refs(source)
    if not refs or g is None or g.is_empty:
        return 0
    lines = sh.linestrings(_path(x[n.edges[:, 0]], x[n.edges[:, 1]], flip))
    lengths = dict(zip(map(tuple, n.edges), sh.length(sh.intersection(lines, g))))
    for v, part in (detail or {}).items():
        j = n.index[v]
        u = n.index[part["root"]]
        for _, dest in part["exits"]:
            t = n.index[dest]
            lengths[tuple(sorted((u, t)))] = lengths.get((min(u, j), max(u, j)), 0.0) + lengths.get(
                (min(t, j), max(t, j)), 0.0
            )
    return int(sum((lengths.get(p, 0.0) >= 2.0) != expected for p, expected in refs.items()))


def _harmonize(source: _Network, n: _Network, x, flip, g, detail):
    refs = _track_refs(source)
    if not refs or g is None or g.is_empty:
        return g
    base = g
    sig = _signature(g)
    pts = sh.points(x[: len(source.index)])
    wet = sh.contains(g, pts)
    clearance = np.minimum(6.0, sh.distance(g.boundary, pts)) - 0.25
    lines = dict(zip(map(tuple, n.edges), sh.linestrings(_path(x[n.edges[:, 0]], x[n.edges[:, 1]], flip))))
    for v, part in (detail or {}).items():
        j = n.index[v]
        u = n.index[part["root"]]
        for _, dest in part["exits"]:
            t = n.index[dest]
            a_line = lines.get((min(u, j), max(u, j)))
            b_line = lines.get((min(t, j), max(t, j)))
            if a_line is not None and b_line is not None:
                lines[tuple(sorted((u, t)))] = sh.line_merge(sh.union(a_line, b_line))
    valid_refs = [(p, expected) for p, expected in refs.items() if p in lines]
    if not valid_refs:
        return g
    curves = np.array([lines[p] for p, _ in valid_refs])
    wanted = np.array([expected for _, expected in valid_refs], dtype=bool)

    def conflicts(trial):
        lengths = sh.length(sh.intersection(curves, trial))
        return np.where(wanted, lengths < 6.0, lengths > 0.05)

    bad = conflicts(g)
    for idx in np.flatnonzero(bad):
        if not bad[idx]:
            continue
        curve = curves[idx]
        samples = sh.line_interpolate_point(curve, np.linspace(0.15, 0.85, 11), normalized=True)
        inside = sh.contains(g, samples)
        depth = sh.distance(g.boundary, samples)
        if wanted[idx]:
            probe = samples[depth.argmin()]
        elif inside.any():
            probe = samples[(inside * depth).argmax()]
        else:
            probe = sh.line_interpolate_point(curve.intersection(g), 0.5, normalized=True)
        if probe.is_empty:
            continue
        p, q = np.array(sh.shortest_line(probe, g.boundary).coords)
        vec = p - q
        d = float(np.linalg.norm(vec))
        if not (0.01 < d < 40.0):
            continue
        for extra in (7.0, 16.0):
            drag = vec * (d + extra) / d
            radius = max(26.0, 1.55 * (d + extra))

            def push(y):
                return y + np.exp(-np.sum((y - q) ** 2, axis=1) / radius**2)[:, None] * drag

            trial = sh.transform(sh.segmentize(g, 9), push).simplify(0.38, preserve_topology=True)
            if (
                not trial.is_valid
                or _signature(trial) != sig
                or trial.length > 1.08 * base.length
                or np.any(sh.contains(trial, pts) != wet)
                or np.any(sh.distance(trial.boundary, pts) < clearance)
            ):
                continue
            after = conflicts(trial)
            if (
                not after[idx]
                and not np.any(after & ~bad)
                and base.symmetric_difference(trial).area < 0.14 * base.area
            ):
                g, bad = trial, after
                break
    return g


def _wrap_station_name(name: str) -> str:
    if not name:
        return name
    if "（" in name and len(name) >= 7:
        return name.replace("（", "\n（", 1)
    if len(name) >= 7 and name.endswith("有轨电车站"):
        return name[:-5] + "\n有轨电车站"
    return name


def _wrap_facility_name(name: str) -> str:
    if len(name) > 14:
        words = name.split(" ")
        if len(words) > 1:
            cut = min(range(1, len(words)), key=lambda i: abs(2 * len(" ".join(words[:i])) - len(name)))
            return " ".join(words[:cut]) + "\n" + " ".join(words[cut:])
    return name


def _estimate_text_box(text: str, *, facility: bool = False) -> tuple[float, float]:
    lines = text.split("\n") or [""]
    font_px = 12.0 if facility else 16.0
    line_h = 14.0 if facility else 18.0
    max_w = 0.0
    for line in lines:
        w = 0.0
        for ch in line:
            w += font_px if ord(ch) > 127 else font_px * 0.58
        max_w = max(max_w, w)
    if facility:
        return max(25.0, 28.0 + max_w), max(25.0, len(lines) * line_h + 2.0)
    return max(12.0, max_w + 4.0), max(14.0, len(lines) * line_h)


def _label_candidates(x, y, w, h, facility):
    for rank, (u, v) in enumerate([(1, 0), (-1, 0), (0, -1), (0, 1), (1, -1), (-1, -1), (1, 1), (-1, 1)]):
        for radius in ([16, 36, 60] if facility else [11, 19]):
            left = x + radius * u + (u - 1) * w / 2
            top = y + radius * v + (v - 1) * h / 2
            yield (left, top, left + w, top + h), rank * 0.05 + radius * (0.10 if facility else 0.21)
            if u == 0:
                for ratio in (-0.35, 0.35):
                    a = left + ratio * w
                    yield (a, top, a + w, top + h), rank * 0.05 + radius * 0.2 + 1.0
    if not facility:
        for u in (-1, 1):
            for v in (-1, 1):
                for dx, dy in [(8, 28), (23, 5), (18, 27), (30, 12)]:
                    a = x + u * dx + (u - 1) * w / 2
                    b = y + v * dy + (v - 1) * h / 2
                    yield (a, b, a + w, b + h), 7.5 + 0.05 * (dx + dy)


def _pair_descent(cost, group, i, j):
    ids = [np.flatnonzero(group == q) for q in range(int(group.max()) + 1)]
    chosen = np.array([v[cost[v].argmin()] for v in ids])
    penalty = np.zeros(len(cost))
    links = [[] for _ in cost]
    for a, b in zip(i, j):
        links[a].append(b)
        links[b].append(a)
    links = [np.array(v, dtype=int) for v in links]
    for a in chosen:
        penalty[links[a]] += 500
    pairs = sorted(set(zip(group[i], group[j])))
    for sweep in range(6):
        changed = False
        for a, b in pairs[::1 if sweep % 2 == 0 else -1]:
            old = chosen[a], chosen[b]
            left, right = ids[a], ids[b]
            value = cost[old[0]] + cost[old[1]] + penalty[old[0]] + penalty[old[1]]
            if penalty[old[0]] == penalty[old[1]] == 0 and value < 1e-6 + cost[left[0]] + cost[right[0]]:
                continue
            for t in old:
                penalty[links[t]] -= 500
            s = cost[left, None] + penalty[left, None] + cost[right] + penalty[right]
            for r, t in enumerate(left):
                if links[t].size:
                    s[r] += 500 * np.isin(right, links[t], kind="table")
            r, c = np.unravel_index(s.argmin(), s.shape)
            chosen[a], chosen[b] = left[r], right[c]
            changed |= (chosen[a], chosen[b]) != old
            for t in (chosen[a], chosen[b]):
                penalty[links[t]] += 500
        if not changed:
            break
    return chosen


def _place_labels(stations, facilities, n: _Network, x, routes, int_sizes):
    items = []
    for st in stations:
        if st.get("virtual") or not st.get("name"):
            continue
        w, h = _estimate_text_box(st["name"], facility=False)
        items.append(("station", st, n.index[st["id"]], (w, h)))
    for fac in facilities:
        sid = fac["station_id"]
        if sid not in n.index:
            continue
        w, h = _estimate_text_box(fac.get("name", ""), facility=True)
        items.append(("facility", fac, n.index[sid], (w, h)))
    if not items:
        return
    boxes, prices, group = [], [], []
    for idx, (kind, _, node_i, (w, h)) in enumerate(items):
        for box, price in _label_candidates(x[node_i, 0], x[node_i, 1], w, h, kind == "facility"):
            boxes.append(box)
            prices.append(price)
            group.append(idx)
    rects = sh.box(*np.array(boxes).T)
    cost = np.array(prices, dtype=float)
    group = np.array(group, dtype=int)
    for geom, distance, penalty in ((routes, 5.6, 80.0), (sh.points(x), 9.0, 160.0)):
        if len(geom):
            r, _ = sh.STRtree(geom).query(rects, predicate="dwithin", distance=distance)
            cost += penalty * np.bincount(r, minlength=len(cost))
    for sid, size in int_sizes.items():
        if size > 10 and sid in n.index:
            pos = sh.Point(x[n.index[sid]])
            cost += 160.0 * sh.dwithin(pos, rects, size / 2.0 + 2.0)
    floor = np.full(len(items), np.inf)
    np.minimum.at(floor, group, cost)
    keep = np.flatnonzero(cost <= floor[group] + 91.0)
    keep = np.concatenate([
        ids[np.argsort(cost[ids], kind="stable")[:32]]
        for q in range(len(items))
        if len(ids := keep[group[keep] == q])
    ])
    rects, cost, group = rects[keep], cost[keep], group[keep]
    i, j = sh.STRtree(rects).query(rects, predicate="dwithin", distance=2.5)
    mask = (i < j) & (group[i] != group[j])
    i, j = i[mask], j[mask]
    chosen = _pair_descent(cost, group, i, j)
    for sel in chosen:
        kind, obj, node_i, (_, h) = items[int(group[sel])]
        left, top, _, _ = boxes[int(keep[sel])]
        if kind == "facility":
            obj["x"] = round(float(left + 12.5), 2)
            obj["y"] = round(float(top + h / 2.0), 2)
            obj["text_x"] = round(float(left + 28.0), 2)
            obj["text_y"] = round(float(top + h / 2.0 - (7.0 if "\n" in obj.get("name", "") else 0.0)), 2)
        else:
            # RMP 站名文本锚点位于文字盒中部偏下，相对站心记录 preciseNameOffsets。
            obj["name_offset"] = {
                "x": round(float(left - x[node_i, 0]), 2),
                "y": round(float(top + h / 2.0 - x[node_i, 1]), 2),
                "anchor": "start",
            }


def apply_river_layout(
    session,
    model,
    layout,
    water,
    stations,
    facilities,
    *,
    display_water: bool,
    check=None,
):
    """在基础布局之上运行 river 八向格网、涉水岸线协调与成对标注排布。

    返回 (stations, lines, water, facilities, extra_draft_fields) 或在退化输入时返回 None。
    """
    if len(stations) < 2:
        return None
    chains = {
        line.id: [[str(ident) for ident in chain] for chain in layout.source_chains[line.id]]
        for line in model.lines
        if layout.source_chains.get(line.id)
    }
    if not chains:
        return None
    from .schematic import _station_data

    world_xy = _station_data(model.stations, 0)[0]
    anchors = {
        str(k): layout.to_px(wx / layout.spacing_m, wy / layout.spacing_m)
        for k, (wx, wy) in world_xy.items()
    }
    ref_water = None
    if display_water:
        raw_water = session.water_geometry()
        ref_water = None if raw_water is None else water_surface(raw_water)
    if ref_water is not None and not ref_water.is_empty:
        sh.prepare(ref_water)
        wet = {str(s.id): bool(ref_water.contains(sh.Point(s.position.x, s.position.z))) for s in model.stations}
    else:
        wet = {str(s.id): False for s in model.stations}

    legs_map = {}
    track_water = {}
    for k, legs in model.physical_legs.items():
        legs_map[k] = [([str(sid) for sid in v.stations], list(v.segment_ids)) for v in legs]
        tw = []
        for v in legs:
            if ref_water is None or ref_water.is_empty or len(v.stations) != 2 or len(v.points) < 2 or not v.segment_ids:
                tw.append(None)
                continue
            track = sh.LineString([(p.x, p.z) for p in v.points])
            tw.append(round(float(track.intersection(ref_water).length), 2))
        track_water[k] = tw

    facility_stations = [f["station_id"] for f in facilities]
    water_geom = water if (display_water and water is not None and not water.is_empty) else None
    source = _Network(
        deepcopy(stations), chains, anchors, wet, legs_map, track_water, facility_stations, water_geom
    )
    if len(source.edges) == 0 or source.median <= 1e-6:
        return None

    try:
        n, detail = _expand_corridors(source)
        river = _River(source, n) if (water_geom is not None and not water_geom.is_empty) else None
        x, flip = n.lattice(n.smooth(), river=river, check=check)
        x = x * UNIT
    except Exception as exc:
        if type(exc).__name__ == "RmpCancelled":
            raise
        LOG.warning("RMP river layout fell back to baseline: %s", exc)
        return None

    out_stations = deepcopy(n.stations)
    for row, pos in zip(out_stations, x):
        row["x"] = round(float(pos[0]), 2)
        row["y"] = round(float(pos[1]), 2)
        if not row.get("virtual"):
            row["name"] = _wrap_station_name(row.get("name", ""))

    # 并线换乘站按最大并线数适当扩大图标尺寸。
    int_sizes = {}
    for i, adj in n.adj.items():
        sid = out_stations[i]["id"]
        if out_stations[i].get("transfer"):
            max_parallel = max((len(n.lines[tuple(sorted((i, j)))]) for j, _ in adj), default=1)
            size = min(23, 7 * (max_parallel - 1) + 5)
            if size > 10:
                int_sizes[sid] = size
                out_stations[i]["int_size"] = size

    out_facilities = deepcopy(facilities)
    for fac in out_facilities:
        fac["name"] = _wrap_facility_name(fac.get("name", ""))
        sid = fac["station_id"]
        if sid in n.index:
            px, py = x[n.index[sid]]
            fac["x"] = round(float(px + 26.0), 2)
            fac["y"] = round(float(py - 26.0), 2)

    out_water = water
    if water_geom is not None and not water_geom.is_empty:
        try:
            real_x = x[: len(source.index)]
            wet_arr = np.array([source.wet.get(k, False) for k in source.index], dtype=bool)
            g, strength = _warp_water(source, real_x, True)
            g = _finish_water(_clear_banks(g, real_x, wet_arr), real_x)
            if strength and source.track_water:
                fixed, _ = _warp_water(source, real_x, False)
                fixed = _finish_water(_clear_banks(fixed, real_x, wet_arr), real_x)

                def _penalty(surface):
                    return (
                        int(np.count_nonzero(sh.contains(surface, sh.points(real_x)) != wet_arr)),
                        _crossing_errors(source, n, x, flip, surface, detail),
                    )

                if _penalty(fixed) < _penalty(g):
                    g = fixed
            out_water = _harmonize(source, n, x, flip, g, detail)
        except Exception as exc:
            LOG.warning("RMP river water harmonization fell back: %s", exc)
            out_water = sh.transform(water_geom, lambda p: p * (UNIT / source.median))

    routes = sh.linestrings(_path(x[n.edges[:, 0]], x[n.edges[:, 1]], flip))
    _place_labels(out_stations, out_facilities, n, x, routes, int_sizes)

    edge_orientations = {}
    for (i, j), f in zip(n.edges, flip):
        u_id, v_id = out_stations[i]["id"], out_stations[j]["id"]
        edge_orientations[f"{u_id}|{v_id}"] = bool(f)

    out_lines = [
        {
            "source_line_id": line.id,
            "source_name": line.name,
            "source_color": line.user_color,
            "chains": n.chains[line.id],
        }
        for line in model.lines
        if n.chains.get(line.id)
    ]
    extra = {
        "edge_orientations": edge_orientations,
        "corridors": detail,
        "river_style": True,
    }
    return out_stations, out_lines, out_water, out_facilities, extra
