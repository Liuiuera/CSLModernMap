"""3D 树木资源。按 256 米分块，块内坐标以 1/16 米为单位。"""
from __future__ import annotations

import base64
import json

import numpy as np

from .cmm.trees import TreeData

# 竹类与未知树形共用通用树冠。Viewer 只接收实际绘制的四种模型。
_MODELS = {"unknown": 0, "broadleaf": 1, "conifer": 2, "palm": 3, "bamboo": 0}
_BLOCK = np.dtype([("x", "<i2"), ("z", "<i2"), ("first", "<u4")])
_TREE = np.dtype([("x", "<u2"), ("z", "<u2"), ("height", "u1"), ("form", "u1")])


def _inside(x, z, bounds):
    x0, z0, x1, z1 = bounds
    return (x >= x0) & (x < x1) & (z >= z0) & (z < z1)


def has_trees(trees: TreeData | None, bounds) -> bool:
    return bool(trees and trees.count and trees.independent_tree_mask(bounds).any())


def _encode(blocks, records):
    raw = blocks.tobytes() + records.tobytes()
    return json.dumps(dict(v=1, blocks=len(blocks), count=len(records),
                           data=base64.b64encode(raw).decode("ascii")), separators=(",", ":"))


def pack_trees(trees: TreeData, bounds) -> str | None:
    ids = np.flatnonzero(trees.independent_tree_mask(bounds))
    if not ids.size:
        return None
    x, z = trees.x[ids], trees.z[ids]
    ix, iz = np.floor(x / 256), np.floor(z / 256)
    if min(ix.min(), iz.min()) < -32768 or max(ix.max(), iz.max()) > 32767:
        raise ValueError("3D tree block outside int16 range")
    key = ix.astype(np.int64) * 65536 + iz.astype(np.int64)
    order = key.argsort(kind="stable")
    starts = np.r_[0, np.flatnonzero(np.diff(key[order])) + 1]
    blocks = np.empty(len(starts), dtype=_BLOCK)
    blocks["x"], blocks["z"], blocks["first"] = ix[order[starts]], iz[order[starts]], starts
    records = np.empty(len(ids), dtype=_TREE)
    for name, coord, tile in (("x", x, ix), ("z", z, iz)):
        records[name] = np.minimum(np.rint((coord - tile * 256) * 16), 4095)[order]
    ids = ids[order]
    records["height"] = trees.height[ids]
    forms = np.array([_MODELS[item.form] for item in trees.types], dtype="u1")
    records["form"] = forms[trees.type_id[ids]]
    return _encode(blocks, records)


def clip_embedded_trees(source: str, bounds) -> str | None:
    """已有内嵌场景再次裁剪时，只重排块索引，保留实例原始字节。"""
    data = json.loads(source)
    raw = base64.b64decode(data["data"])
    blocks = np.frombuffer(raw, _BLOCK, count=data["blocks"])
    records = np.frombuffer(raw, _TREE, offset=blocks.nbytes)
    lengths = np.diff(np.r_[blocks["first"], len(records)])

    def coord(name):
        return np.repeat(blocks[name].astype(np.int32), lengths) * 256 + records[name] / 16

    keep = _inside(coord("x"), coord("z"), bounds)
    if not keep.any():
        return None
    counts = np.add.reduceat(keep, blocks["first"])
    selected = blocks[counts > 0]
    selected["first"] = (counts.cumsum() - counts)[counts > 0]
    return _encode(selected, records[keep])
