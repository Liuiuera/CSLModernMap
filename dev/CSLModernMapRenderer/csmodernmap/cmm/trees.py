"""CMM trees v1. All columns are read-only views over a single ZIP member."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import IntEnum
import re

import numpy as np

MEMBER = "trees.bin"
BYTES_PER_TREE = 16
MAX_BYTES = 256 << 20
OWNER_MASK = 7
DEAD = 8
HEIGHT_UNKNOWN = 0
HEIGHT_OVERFLOW = 255


class TreeOwner(IntEnum):
    INDEPENDENT = 0
    ROAD = 1
    BUILDING = 2
    OTHER = 3
    UNKNOWN = 4


@dataclass(frozen=True)
class TreeType:
    asset: str
    kind: str
    form: str
    foliage_color: str | None

    @classmethod
    def from_dict(cls, row):
        if not isinstance(row, dict):
            raise ValueError("Invalid tree type")
        asset = row.get("asset")
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError("Missing tree asset name")
        if row.get("kind") not in ("unknown", "tree", "shrub", "grass"):
            raise ValueError("Invalid tree kind")
        if row.get("form") not in ("unknown", "broadleaf", "conifer", "palm", "bamboo"):
            raise ValueError("Invalid tree form")
        color = row.get("foliage_color")
        if color is not None and (not isinstance(color, str) or not re.fullmatch("#[0-9a-fA-F]{6}", color)):
            raise ValueError("Invalid tree foliage color")
        return cls(asset, row["kind"], row["form"], color)


@dataclass(frozen=True, eq=False, repr=False)
class TreeData:
    types: tuple[TreeType, ...]
    payload: bytes

    @property
    def count(self):
        return len(self.payload) // BYTES_PER_TREE

    @property
    def x(self):
        return np.frombuffer(self.payload, "<f4", self.count)

    @property
    def z(self):
        return np.frombuffer(self.payload, "<f4", self.count, 4 * self.count)

    @property
    def y(self):
        return np.frombuffer(self.payload, "<f4", self.count, 8 * self.count)

    @property
    def type_id(self):
        return np.frombuffer(self.payload, "<u2", self.count, 12 * self.count)

    @property
    def height(self):
        """Half metres. Zero means unknown, 255 means greater than 127 m."""
        return np.frombuffer(self.payload, "u1", self.count, 14 * self.count)

    @property
    def flags(self):
        return np.frombuffer(self.payload, "u1", self.count, 15 * self.count)

    def independent_tree_mask(self, bounds):
        """2D 林区和 3D 实例共用的独立活乔木范围，保留同位置实例。"""
        x0, z0, x1, z1 = bounds
        x, z = self.x, self.z
        woody = np.array([item.kind == "tree" for item in self.types], dtype=bool)
        return (woody[self.type_id] & ((self.flags & (OWNER_MASK | DEAD)) == 0)
                & (x >= x0) & (x < x1) & (z >= z0) & (z < z1))

    def manifest(self):
        return {"version": 1, "member": MEMBER, "count": self.count,
                "types": [asdict(item) for item in self.types]}

    @classmethod
    def read(cls, info, size, member):
        if (not isinstance(info, dict) or type(info.get("version")) is not int
                or info["version"] != 1 or info.get("member") != MEMBER):
            raise ValueError("Invalid CMM trees v1 manifest")
        count = info.get("count")
        if type(count) is not int or count < 0 or count * BYTES_PER_TREE != size:
            raise ValueError("trees.bin size does not match tree count")
        rows = info.get("types")
        if not isinstance(rows, list) or len(rows) > 65536 or (count and not rows):
            raise ValueError("Invalid CMM tree type table")
        types = tuple(TreeType.from_dict(row) for row in rows)
        trees = cls(types, member(MEMBER))
        if not all(np.isfinite(column).all() for column in (trees.x, trees.z, trees.y)):
            raise ValueError("Non-finite tree position")
        if count and trees.type_id.max() >= len(types):
            raise ValueError("Invalid tree type index")
        if np.any((trees.flags & OWNER_MASK) > TreeOwner.UNKNOWN) or np.any(trees.flags & 0xf0):
            raise ValueError("Invalid tree flags")
        return trees
