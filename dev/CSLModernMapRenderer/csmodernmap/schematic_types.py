"""示意图布局结果、布局异常与世界坐标方向。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


def orient_world(x: float, z: float, rotation: int = 0) -> Tuple[float, float]:
    """按主图同源方向把世界 ``(x, z)`` 转成屏幕布局坐标。

    主图的基础方向为 ``(-z, -x)``，再施加用户选择的顺时针旋转。
    示意图必须在布局前使用同一矩阵；若直接使用 ``(x, z)``，
    90° 时会得到 ``(x, z)`` 对 ``(x, -z)`` 的垂直镜像。
    """
    rot = int(rotation or 0) % 360
    if rot == 0:
        return (-z, -x)
    if rot == 90:
        return (x, -z)
    if rot == 180:
        return (z, x)
    if rot == 270:
        return (-x, z)
    raise ValueError(f"rotation must be 0/90/180/270, got {rotation!r}")


class SchematicLayoutError(Exception):
    """一次网格布局不可行（数据异常 / 搜索超限）。"""


@dataclass
class SchematicResult:
    """站位、源站序与像素变换。地理草稿使用未吸附的网格坐标。"""

    positions: Dict[int, Tuple[float, float]] = field(default_factory=dict)
    # id(transport) → 诊断点列（轨道可含拐点，环线首尾闭合）
    routes: Dict[int, List[Tuple[float, float]]] = field(default_factory=dict)
    # id(transport) → 站点顶点索引（routes 下标，有序）
    station_indices: Dict[int, List[int]] = field(default_factory=dict)
    # 分支线路除主链外的独立几何部件；每个部件拥有自己的站点索引。
    route_parts: Dict[int, List[List[Tuple[float, float]]]] = field(default_factory=dict)
    part_station_indices: Dict[int, List[List[int]]] = field(default_factory=dict)
    # 逻辑组 id → 网格格点
    node_grid: Dict[object, Tuple[float, float]] = field(default_factory=dict)
    # 对向线路对象 id → 主线对象 id
    route_alias: Dict[int, int] = field(default_factory=dict)
    # id(transport) → (拓扑类型, 原始腿数, 折叠腿数)
    topology_stats: Dict[int, Tuple[str, int, int]] = field(default_factory=dict)
    # 网格 → 像素：px = gx*scale+ox, py = gy*scale+oz
    transform: Tuple[float, float, float] = (1.0, 0.0, 0.0)
    adaptive_x: Optional[Dict[int, float]] = None
    adaptive_y: Optional[Dict[int, float]] = None
    spacing_m: float = 0.0
    adaptive_strength: float = 0.0
    fallback_strategy: str = "requested"
    layout_failures: Tuple[str, ...] = ()
    needs_visual_adjustment: bool = False
    # 保留稳定的源线路和逻辑站点标识，供后续编辑使用。
    source_chains: Dict[int, Tuple[Tuple[object, ...], ...]] = field(default_factory=dict)
    placement_metrics: dict = field(default_factory=dict)
    rotation: int = 0
    # 实体站台可能不连续；绘图片段的停靠点独立于完整的源站序。
    part_station_ids: Dict[int, List[List[str]]] = field(default_factory=dict)

    def to_px(self, gx: float, gy: float) -> Tuple[float, float]:
        s, ox, oz = self.transform
        if self.adaptive_x is None or self.adaptive_y is None:
            return (gx * s + ox, gy * s + oz)

        def value(mapping: Dict[int, float], coord: int) -> float:
            if coord in mapping:
                return mapping[coord]
            keys = sorted(mapping)
            if not keys:
                return coord * s + (ox if mapping is self.adaptive_x else oz)
            if coord <= keys[0]:
                return mapping[keys[0]] + (coord - keys[0]) * s
            if coord >= keys[-1]:
                return mapping[keys[-1]] + (coord - keys[-1]) * s
            lo = max(k for k in keys if k < coord)
            hi = min(k for k in keys if k > coord)
            t = (coord - lo) / (hi - lo)
            return mapping[lo] + (mapping[hi] - mapping[lo]) * t

        return (value(self.adaptive_x, gx), value(self.adaptive_y, gy))
