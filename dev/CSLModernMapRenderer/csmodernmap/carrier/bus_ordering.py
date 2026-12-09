"""沿实际行车关系排列走廊槽位，优先减少节点交叉，再减少相邻线路的分离。"""
from collections import defaultdict
from itertools import combinations
import math


def port_angle(edge, node):
    points = edge.axis if node == edge.start else reversed(edge.axis)
    points = iter(points)
    origin = next(points)
    end = next(point for point in points if point != origin)
    return math.atan2(end[1] - origin[1], end[0] - origin[0])


def _order_groups(edges, joins, incident):
    # 所有服务都连续通过的二度节点，两侧共用一个排列变量。
    neighbors = defaultdict(list)
    for node, ports in incident.items():
        if len(ports) != 2:
            continue
        a, b = ports
        owners = edges[a].order
        if len(owners) < 2 or owners != edges[b].order:
            continue
        if {line for line, _, _ in joins.get(node, ())} != set(owners):
            continue
        flip = (edges[a].start == node) == (edges[b].start == node)
        neighbors[a].append((b, flip))
        neighbors[b].append((a, flip))

    visited = set()
    for index, edge in enumerate(edges):
        if index in visited or len(edge.order) < 2:
            continue
        stack = [(index, False)]
        group = []
        while stack:
            current, reverse = stack.pop()
            if current in visited:
                continue
            visited.add(current)
            group.append((current, reverse))
            stack.extend((other, reverse ^ flip) for other, flip in neighbors[current])
        yield group


def _score(events, slots):
    crossings = separations = 0
    for node, ports, both_shared in events:
        a, b, c, d = [(rank, slots[node, edge][line]) for rank, edge, line in ports]
        a, b = sorted((a, b))
        c, d = sorted((c, d))
        crossings += (a < c < b) != (a < d < b)
        if both_shared:
            separations += (abs(a[1] - c[1]) == 1) != (abs(b[1] - d[1]) == 1)
    return crossings, separations


def _candidates(order):
    yield order[::-1]
    for a, b in combinations(range(len(order)), 2):
        trial = list(order)
        trial[a], trial[b] = trial[b], trial[a]
        yield tuple(trial)


def order_corridors(edges, joins):
    """写回各走廊规范方向的线序，返回优化前后的 (交叉, 分离) 数。"""
    incident = defaultdict(list)
    for index, edge in enumerate(edges):
        for node in (edge.start, edge.end):
            incident[node].append(index)
    events = []
    affected = defaultdict(set)
    for node, trips in joins.items():
        ports = sorted(incident[node], key=lambda i: (port_angle(edges[i], node), i))
        ranks = {edge: rank for rank, edge in enumerate(ports)}
        for (line, a, b), (other, c, d) in combinations(sorted(trips), 2):
            if line == other or not {a, b}.intersection((c, d)):
                continue
            ports_used = [(ranks[e], e, lid) for e, lid in
                          ((a, line), (b, line), (c, other), (d, other))]
            for _, edge, _ in ports_used:
                affected[edge].add(len(events))
            events.append((node, ports_used, (a, b) == (c, d)))

    slots = {}

    def assign(index, order):
        edge = edges[index]
        edge.order = order
        for node, sequence in ((edge.start, order), (edge.end, reversed(order))):
            slots[node, index] = {line: slot for slot, line in enumerate(sequence)}

    def apply(group, order):
        for index, reverse in group:
            assign(index, order[::-1] if reverse else order)

    for index, edge in enumerate(edges):
        assign(index, edge.order)
    before = _score(events, slots)
    tasks = []
    for group in _order_groups(edges, joins, incident):
        indices = {i for edge, _ in group for i in affected[edge]}
        tasks.append((group, [events[i] for i in sorted(indices)]))
        apply(group, edges[group[0][0]].order)

    changed = True
    while changed:
        changed = False
        for group, local in tasks:
            current = edges[group[0][0]].order
            best, winner = _score(local, slots), current
            for candidate in _candidates(current) if local else ():
                apply(group, candidate)
                score = _score(local, slots)
                if score < best:
                    best, winner = score, candidate
            apply(group, winner)
            changed |= winner != current

    after = _score(events, slots)
    # 一致化整段的初始线序也可能恶化两端的分岔；此时保留固定基线。
    if after > before:
        for edge in edges:
            edge.order = tuple(sorted(edge.order))
        after = before
    return before, after
