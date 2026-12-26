"""CS1 grid outlines. Integer corners are relative to the exported lower-left grid origin."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from math import isfinite


@dataclass(frozen=True)
class GridOutline:
    origin: tuple[float, float]
    rings: tuple[tuple[tuple[int, int], ...], ...]

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or "origin" not in value or "rings" not in value:
            raise ValueError("Grid outline requires origin and rings")
        x, z = value["origin"]
        if not (isfinite(x) and isfinite(z)):
            raise ValueError("Non-finite grid outline origin")
        rings = []
        for raw in value["rings"]:
            ring = tuple((col, row) for col, row in raw)
            if len(ring) < 4:
                raise ValueError("Grid outline needs at least four corners")
            for i, (col, row) in enumerate(ring):
                if type(col) is not int or type(row) is not int or min(col, row) < 0:
                    raise ValueError("Grid corners must be non-negative integers")
                a, b = ring[i-1]
                if (a == col) == (b == row):
                    raise ValueError("Grid outline edges must be horizontal or vertical")
            rings.append(ring)
        if not rings:
            raise ValueError("Empty grid outline")
        result = cls((float(x), float(z)), tuple(rings))
        if not result.bands:
            raise ValueError("Grid outline has no interior")
        return result

    @cached_property
    def bands(self):
        """Half-open row bands sharing the same sorted x crossings, including holes."""
        changes = defaultdict(list)
        for ring in self.rings:
            for i, (x, y) in enumerate(ring):
                u, v = ring[i-1]
                if x == u:
                    changes[y].append(x)
                    changes[v].append(x)
        active, bands = set(), []
        top = 0
        for y in sorted(changes):
            if active:
                bands.append((top, y, tuple(sorted(active))))
            for x in changes[y]:
                if x in active:
                    active.remove(x)
                else:
                    active.add(x)
            top = y
        return tuple(bands)

    def rectangles(self, cell):
        ox, oz = self.origin
        for top, bottom, xs in self.bands:
            for left, right in zip(xs[::2], xs[1::2]):
                yield ox+left*cell, oz+top*cell, ox+right*cell, oz+bottom*cell

    def contains(self, x, z, cell):
        # Match the legacy nearest-cell lookup, including ties exactly on a grid line.
        col = round((x-self.origin[0])/cell-.5)
        row = round((z-self.origin[1])/cell-.5)
        index = bisect_right(self.bands, (row, float("inf"))) - 1
        if index < 0:
            return False
        _, end, xs = self.bands[index]
        return row < end and bool(bisect_right(xs, col) % 2)

    @cached_property
    def cell_count(self):
        return sum((bottom-top) * sum(r-l for l, r in zip(xs[::2], xs[1::2]))
                   for top, bottom, xs in self.bands)

    def centroid(self, cell):
        x = z = 0
        for top, bottom, xs in self.bands:
            for left, right in zip(xs[::2], xs[1::2]):
                size = (bottom-top)*(right-left)
                x += (left+right)*size
                z += (top+bottom)*size
        return (self.origin[0]+cell*x/(2*self.cell_count),
                self.origin[1]+cell*z/(2*self.cell_count))
